"""Validly signed tokens that must still be refused, and tenant relationships at the boundary.

The tokens here are signed with the app's real key, so the signature check passes and only the
server-side checks (session, user, organisation, role, permissions version) stand between the
token and the data. A forged token with every claim correct is the positive control.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.modules.auth.tokens import AccessTokenService
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app, scalar
from tests.integration.security.assertions import assert_unauthenticated
from tests.integration.security.world import (
    API,
    PASSWORD,
    Principal,
    World,
    add_customer,
    add_staff,
    expect,
)

ME = f"{API}/auth/me"


def forged(tokens: AccessTokenService, principal: Principal, **claims: object) -> dict[str, str]:
    values: dict[str, object] = {
        "user_id": principal.user_id,
        "organization_id": principal.organization_id,
        "role": principal.role,
        "session_id": principal.session_id,
        "permissions_version": 1,
        "now": datetime.now(UTC),
        **claims,
    }
    token = tokens.issue(**values).token  # type: ignore[arg-type]
    return {"Authorization": f"Bearer {token}"}


def fresh_agent(client: TestClient, tokens: AccessTokenService, world: World) -> Principal:
    return add_staff(client, tokens, world.a, "agent")


def test_forged_token_with_correct_claims_is_accepted(
    client: TestClient, tokens: AccessTokenService, world: World
) -> None:
    """Positive control: without it every 401 below could just mean "forging is broken"."""
    response = client.get(ME, headers=forged(tokens, world.a.agent))
    assert response.status_code == 200, response.text
    assert response.json()["organization"]["id"] == str(world.a.id)


MIXES: dict[str, Callable[[World], dict[str, object]]] = {
    "org-B-with-A-user-and-session": lambda w: {"organization_id": w.b.id},
    "A-user-with-B-session": lambda w: {"session_id": w.b.agent.session_id},
    "B-user-with-A-org": lambda w: {"user_id": w.b.agent.user_id},
    "A-user-with-another-A-users-session": lambda w: {"session_id": w.a.admin.session_id},
    "unknown-organisation": lambda w: {"organization_id": uuid.uuid4()},
    "unknown-session": lambda w: {"session_id": uuid.uuid4()},
    "unknown-user": lambda w: {"user_id": uuid.uuid4()},
    "role-claim-escalated-to-admin": lambda w: {"role": "admin"},
    "stale-permissions-version": lambda w: {"permissions_version": 2},
}


@pytest.mark.parametrize("mix", MIXES, ids=list(MIXES))
def test_signed_tokens_with_mismatched_claims_are_refused(
    mix: str, client: TestClient, tokens: AccessTokenService, world: World
) -> None:
    headers = forged(tokens, world.a.agent, **MIXES[mix](world))
    assert_unauthenticated(client.get(ME, headers=headers))
    assert_unauthenticated(client.get(f"{API}/users", headers=headers))


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE auth_sessions SET revoked_at = now() WHERE id = %(session)s",
        "UPDATE auth_sessions SET created_at = now() - interval '2 days', "
        "expires_at = now() - interval '1 day' WHERE id = %(session)s",
        "UPDATE users SET status = 'disabled' WHERE id = %(user)s",
        "UPDATE users SET permissions_version = permissions_version + 1 WHERE id = %(user)s",
    ],
    ids=["revoked-session", "expired-session", "disabled-user", "permissions-version-bumped"],
)
def test_live_token_stops_working_the_moment_the_database_changes(
    change: str, client: TestClient, tokens: AccessTokenService, urls: StackUrls, world: World
) -> None:
    """Each check on its own: only one fact changes, the session is otherwise valid."""
    agent = fresh_agent(client, tokens, world)
    assert client.get(ME, headers=agent.headers).status_code == 200
    with as_app(urls, world.a.id) as conn:
        result = conn.execute(change, {"session": agent.session_id, "user": agent.user_id})
        assert result.rowcount == 1
    assert_unauthenticated(client.get(ME, headers=agent.headers))


def test_role_change_through_the_api_invalidates_old_tokens_and_permissions(
    client: TestClient, tokens: AccessTokenService, world: World
) -> None:
    agent = fresh_agent(client, tokens, world)
    promoted = client.patch(
        f"{API}/users/{agent.user_id}", json={"role": "admin"}, headers=world.a.admin.headers
    )
    assert promoted.status_code == 200, promoted.text
    # The old token (role=agent, old pv) is dead even though the user now has MORE rights.
    assert_unauthenticated(client.get(ME, headers=agent.headers))
    assert_unauthenticated(client.get(f"{API}/users", headers=agent.headers))


def test_deactivation_through_the_api_kills_tokens_and_login(
    client: TestClient, tokens: AccessTokenService, world: World
) -> None:
    agent = fresh_agent(client, tokens, world)
    response = client.patch(
        f"{API}/users/{agent.user_id}", json={"status": "disabled"}, headers=world.a.admin.headers
    )
    assert response.status_code == 200, response.text
    assert_unauthenticated(client.get(ME, headers=agent.headers))
    login = client.post(
        f"{API}/auth/login",
        json={"org_slug": world.a.slug, "email": agent.email, "password": PASSWORD},
    )
    assert login.status_code == 401


# ------------------------------------------------------------ cross-tenant relationships


def test_accepting_an_invitation_creates_the_account_only_in_the_inviting_organisation(
    client: TestClient, tokens: AccessTokenService, urls: StackUrls, world: World
) -> None:
    """A invites the email of B's agent: the new account belongs to A; B's account is untouched."""
    b_agent = add_staff(client, tokens, world.b, "agent")
    body = expect(
        client.post(
            f"{API}/invitations",
            json={"email": b_agent.email, "role": "agent"},
            headers=world.a.admin.headers,
        ),
        201,
    )
    token = str(body["accept_url"]).split("#token=", 1)[1]
    accepted = expect(
        client.post(
            f"{API}/auth/invitations/accept",
            json={"token": token, "password": PASSWORD, "full_name": "Twin Staff"},
        ),
        201,
    )
    assert accepted["organization_id"] == str(world.a.id)
    assert accepted["user_id"] != str(b_agent.user_id)
    me_b = client.get(ME, headers=b_agent.headers)
    assert me_b.status_code == 200
    assert me_b.json()["organization"]["id"] == str(world.b.id)
    with as_app(urls, world.b.id) as conn:
        assert scalar(conn, "SELECT count(*) FROM users WHERE email = %s", (b_agent.email,)) == 1


def test_the_same_customer_email_in_two_organisations_is_two_separate_identities(
    client: TestClient, tokens: AccessTokenService, urls: StackUrls, world: World
) -> None:
    a_customer = add_customer(client, tokens, world.a)
    registered = expect(
        client.post(
            f"{API}/auth/register",
            json={
                "org_slug": world.b.slug,
                "email": a_customer.email,
                "password": PASSWORD,
                "full_name": "Same Email",
            },
        ),
        201,
    )
    assert registered["organization_id"] == str(world.b.id)
    assert registered["user_id"] != str(a_customer.user_id)
    with as_app(urls, world.a.id) as conn:
        linked = scalar(conn, "SELECT user_id FROM customers WHERE email = %s", (a_customer.email,))
    assert linked == a_customer.user_id  # A's customer profile still points at A's user


def test_credentials_of_one_organisation_do_not_log_in_to_another(
    client: TestClient, world: World
) -> None:
    response = client.post(
        f"{API}/auth/login",
        json={"org_slug": world.b.slug, "email": world.a.admin.email, "password": PASSWORD},
    )
    assert response.status_code == 401
