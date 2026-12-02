"""P2-T5 over HTTP against the real database, Redis and Mailpit: invitations, invitation
acceptance, staff management and roles."""

import hashlib
import secrets
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any, cast
from urllib.parse import urlsplit

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from app.core.database import Database
from app.core.mailer import DisabledMailer
from app.core.tenancy import TenantContext
from app.main import create_app
from app.modules.auth.service import utc_now
from app.modules.users.errors import LastAdminError
from app.modules.users.service import UserManagementService
from tests.auth_support import auth_settings
from tests.integration.conftest import Mailpit, StackUrls
from tests.integration.identity import as_owner, scalar

pytestmark = pytest.mark.integration

PASSWORD = "violet kangaroo eats 7 lemons"
API = "/api/v1"
ClientFactory = Callable[..., TestClient]


@pytest.fixture(scope="module")
def make_client(urls: StackUrls, migrated: None) -> Iterator[ClientFactory]:
    clients: list[TestClient] = []

    def factory(**overrides: Any) -> TestClient:
        settings = auth_settings(
            database_url=urls.app_db,
            redis_url=urls.redis,
            auth_rate_limit_per_minute=10_000,
            public_app_url="https://app.test/",
            **overrides,
        )
        client = TestClient(
            create_app(settings), base_url="https://testserver", raise_server_exceptions=False
        )
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture(scope="module")
def client(make_client: ClientFactory, mailpit: Mailpit) -> TestClient:
    return make_client(smtp_host="127.0.0.1", smtp_port=mailpit.smtp_port)


def bearer(response: httpx.Response) -> dict[str, str]:
    assert response.status_code in (200, 201), response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def signup(client: TestClient) -> dict[str, Any]:
    slug = f"um-{secrets.token_hex(5)}"
    email = f"admin@{slug}.test"
    response = client.post(
        f"{API}/auth/organizations",
        json={
            "organization_name": "Team Co",
            "organization_slug": slug,
            "full_name": "Ada Admin",
            "email": email,
            "password": PASSWORD,
        },
    )
    body = response.json()
    return {
        "slug": slug,
        "org_id": uuid.UUID(body["organization_id"]),
        "user_id": uuid.UUID(body["user_id"]),
        "email": email,
        "headers": bearer(response),
    }


def invite(client: TestClient, admin: dict[str, Any], role: str = "agent") -> dict[str, Any]:
    email = f"staff-{secrets.token_hex(4)}@example.test"
    response = client.post(
        f"{API}/invitations", json={"email": email, "role": role}, headers=admin["headers"]
    )
    assert response.status_code == 201, response.text
    return {**response.json(), "email": email, "response": response}


def token_of(invitation: dict[str, Any]) -> str:
    fragment = urlsplit(str(invitation["accept_url"])).fragment
    assert fragment.startswith("token=")
    return fragment.removeprefix("token=")


def accept(client: TestClient, token: str, **overrides: Any) -> httpx.Response:
    body = {"token": token, "password": PASSWORD, "full_name": "Sam Staff", **overrides}
    return client.post(f"{API}/auth/invitations/accept", json=body)


def login(client: TestClient, slug: str, email: str) -> httpx.Response:
    return client.post(
        f"{API}/auth/login", json={"org_slug": slug, "email": email, "password": PASSWORD}
    )


def staff_member(client: TestClient, admin: dict[str, Any], role: str = "agent") -> dict[str, Any]:
    invitation = invite(client, admin, role)
    response = accept(client, token_of(invitation))
    return {
        "email": invitation["email"],
        "user_id": uuid.UUID(response.json()["user_id"]),
        "headers": bearer(response),
        "response": response,
    }


def problem(response: httpx.Response) -> dict[str, Any]:
    body = dict(response.json())
    body.pop("request_id", None)
    return body


@pytest.fixture
def admin(client: TestClient) -> dict[str, Any]:
    return signup(client)


# ------------------------------------------------------------------------------- invitations


def test_invitation_is_emailed_and_shown_once(
    client: TestClient, admin: dict[str, Any], urls: StackUrls, mailpit: Mailpit
) -> None:
    invitation = invite(client, admin, "agent")
    assert invitation["status"] == "pending"
    assert invitation["role"] == "agent"
    assert invitation["email_sent"] is True
    assert invitation["response"].headers["cache-control"] == "no-store"
    assert invitation["accept_url"].startswith("https://app.test/invitations/accept#token=")
    token = token_of(invitation)

    found = httpx.get(
        f"{mailpit.api_url}/api/v1/search", params={"query": f'to:"{invitation["email"]}"'}
    ).json()["messages"]
    assert len(found) == 1
    message = httpx.get(f"{mailpit.api_url}/api/v1/message/{found[0]['ID']}").json()
    assert "Team Co" in message["Subject"]
    assert invitation["accept_url"] in message["Text"]

    # Only the SHA-256 of the token is stored; expiry is 72 hours.
    with as_owner(urls, admin["org_id"]) as conn:
        stored, hours = conn.execute(
            "SELECT token_hash, extract(epoch FROM expires_at - created_at) / 3600 "
            "FROM invitations WHERE id = %s",
            (uuid.UUID(invitation["id"]),),
        ).fetchone() or (None, None)
    assert stored == hashlib.sha256(token.encode()).digest()
    assert float(hours) == 72


def test_invitation_link_is_returned_when_email_is_disabled(
    make_client: ClientFactory,
) -> None:
    client = make_client()  # no SMTP host
    admin = signup(client)
    invitation = invite(client, admin)
    assert invitation["email_sent"] is False
    assert accept(client, token_of(invitation)).status_code == 201


def test_accepting_creates_the_staff_account_and_logs_in(
    client: TestClient, admin: dict[str, Any]
) -> None:
    invitation = invite(client, admin, "admin")
    response = accept(client, token_of(invitation))
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    assert "resolveai_refresh" in response.headers["set-cookie"]
    me = client.get(f"{API}/auth/me", headers=bearer(response)).json()
    assert me["user"]["email"] == invitation["email"]
    assert me["user"]["role"] == "admin"
    assert me["organization"]["id"] == str(admin["org_id"])
    assert login(client, admin["slug"], invitation["email"]).status_code == 200

    listed = client.get(f"{API}/invitations", headers=admin["headers"]).json()["items"]
    assert {item["id"]: item["status"] for item in listed}[invitation["id"]] == "accepted"


def test_a_link_works_only_once(client: TestClient, admin: dict[str, Any]) -> None:
    token = token_of(invite(client, admin))
    assert accept(client, token).status_code == 201
    again = accept(client, token, full_name="Someone Else")
    assert again.status_code == 400
    assert again.json()["type"].endswith("#invalid-invitation")


def test_concurrent_acceptance_creates_one_account(
    client: TestClient, admin: dict[str, Any], urls: StackUrls
) -> None:
    invitation = invite(client, admin)
    token = token_of(invitation)
    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = sorted(
            r.status_code for r in pool.map(lambda _: accept(client, token), range(4))
        )
    assert statuses == [201, 400, 400, 400]
    with as_owner(urls, admin["org_id"]) as conn:
        assert (
            scalar(conn, "SELECT count(*) FROM users WHERE email = %s", (invitation["email"],)) == 1
        )


def test_expired_revoked_unknown_and_malformed_links_look_the_same(
    client: TestClient, admin: dict[str, Any], urls: StackUrls
) -> None:
    expired = invite(client, admin)
    with as_owner(urls, admin["org_id"]) as conn:
        conn.execute(
            "UPDATE invitations SET created_at = now() - interval '4 days', "
            "expires_at = now() - interval '1 day' WHERE id = %s",
            (uuid.UUID(expired["id"]),),
        )
        conn.commit()
    revoked = invite(client, admin)
    delete = client.delete(f"{API}/invitations/{revoked['id']}", headers=admin["headers"])
    assert delete.status_code == 204

    answers = [
        accept(client, token_of(expired)),
        accept(client, token_of(revoked)),
        accept(client, secrets.token_urlsafe(32)),  # well-formed, unknown
        accept(client, "not-a-token"),
    ]
    assert {response.status_code for response in answers} == {400}
    assert len({str(problem(response)) for response in answers}) == 1


def test_reinviting_replaces_the_pending_link(client: TestClient, admin: dict[str, Any]) -> None:
    first = invite(client, admin)
    second = client.post(
        f"{API}/invitations",
        json={"email": first["email"], "role": "admin"},
        headers=admin["headers"],
    )
    assert second.status_code == 201
    assert accept(client, token_of(first)).status_code == 400
    response = accept(client, token_of(second.json()))
    assert client.get(f"{API}/auth/me", headers=bearer(response)).json()["user"]["role"] == "admin"


def test_invitation_validation(client: TestClient, admin: dict[str, Any]) -> None:
    headers = admin["headers"]
    existing = client.post(
        f"{API}/invitations", json={"email": admin["email"], "role": "agent"}, headers=headers
    )
    assert existing.status_code == 409
    for body in (
        {"email": "x@example.test", "role": "customer"},  # customers register themselves
        {"email": "not-an-email", "role": "agent"},
        {"email": "x@example.test", "role": "agent", "organization_id": str(uuid.uuid4())},
    ):
        assert client.post(f"{API}/invitations", json=body, headers=headers).status_code == 422


def test_acceptance_applies_the_password_policy_and_the_invited_email(
    client: TestClient, admin: dict[str, Any]
) -> None:
    invitation = invite(client, admin)
    token = token_of(invitation)
    weak = accept(client, token, password=invitation["email"])
    assert weak.status_code == 422
    assert accept(client, token, email="other@example.test").status_code == 422  # not settable
    assert accept(client, token).status_code == 201  # still unused after the failures


def test_revoking(client: TestClient, admin: dict[str, Any]) -> None:
    accepted = invite(client, admin)
    assert accept(client, token_of(accepted)).status_code == 201
    response = client.delete(f"{API}/invitations/{accepted['id']}", headers=admin["headers"])
    assert response.status_code == 409
    missing = client.delete(f"{API}/invitations/{uuid.uuid4()}", headers=admin["headers"])
    assert missing.status_code == 404


# -------------------------------------------------------------------------- staff management


def test_users_lists_staff_only_with_filters_and_cursor(
    client: TestClient, admin: dict[str, Any]
) -> None:
    agents = [staff_member(client, admin) for _ in range(2)]
    client.post(
        f"{API}/auth/register",
        json={
            "org_slug": admin["slug"],
            "email": f"cust-{secrets.token_hex(4)}@example.test",
            "password": PASSWORD,
            "full_name": "Cara Customer",
        },
    )
    headers = admin["headers"]
    everyone = client.get(f"{API}/users", headers=headers).json()
    assert {item["role"] for item in everyone["items"]} == {"admin", "agent"}
    assert len(everyone["items"]) == 3
    assert everyone["next_cursor"] is None

    only_agents = client.get(f"{API}/users", params={"role": "agent"}, headers=headers).json()
    assert {item["id"] for item in only_agents["items"]} == {str(a["user_id"]) for a in agents}

    first = client.get(f"{API}/users", params={"limit": 2}, headers=headers).json()
    assert len(first["items"]) == 2
    assert first["next_cursor"]
    rest = client.get(
        f"{API}/users", params={"limit": 2, "cursor": first["next_cursor"]}, headers=headers
    ).json()
    assert len(rest["items"]) == 1
    assert rest["next_cursor"] is None
    seen = [item["id"] for item in first["items"] + rest["items"]]
    assert sorted(seen) == sorted(item["id"] for item in everyone["items"])

    bad_cursor = client.get(f"{API}/users", params={"cursor": "nope"}, headers=headers)
    assert bad_cursor.status_code == 400


def test_role_change_applies_immediately(
    client: TestClient, admin: dict[str, Any], urls: StackUrls
) -> None:
    agent = staff_member(client, admin)
    assert client.get(f"{API}/users", headers=agent["headers"]).status_code == 403

    def permissions_version() -> object:
        with as_owner(urls, admin["org_id"]) as conn:
            return scalar(
                conn, "SELECT permissions_version FROM users WHERE id = %s", (agent["user_id"],)
            )

    before = permissions_version()
    promoted = client.patch(
        f"{API}/users/{agent['user_id']}", json={"role": "admin"}, headers=admin["headers"]
    )
    assert promoted.status_code == 200
    assert promoted.json()["role"] == "admin"
    # pv is bumped on every role/status change (it also covers future permission edits, FR-1.10).
    assert permissions_version() == cast(int, before) + 1
    # The old access token carried the old pv and role: rejected at once.
    assert client.get(f"{API}/auth/me", headers=agent["headers"]).status_code == 401
    fresh = bearer(login(client, admin["slug"], agent["email"]))
    assert client.get(f"{API}/users", headers=fresh).status_code == 200


def test_deactivation_revokes_sessions_and_blocks_login(
    client: TestClient, admin: dict[str, Any], urls: StackUrls
) -> None:
    agent = staff_member(client, admin)
    path = f"{API}/users/{agent['user_id']}"
    response = client.patch(path, json={"status": "disabled"}, headers=admin["headers"])
    assert response.status_code == 200
    assert response.json()["status"] == "disabled"
    assert client.get(f"{API}/auth/me", headers=agent["headers"]).status_code == 401
    with as_owner(urls, admin["org_id"]) as conn:
        active = scalar(
            conn,
            "SELECT count(*) FROM auth_sessions WHERE user_id = %s AND revoked_at IS NULL",
            (agent["user_id"],),
        )
    assert active == 0
    assert login(client, admin["slug"], agent["email"]).status_code == 401

    again = client.patch(path, json={"status": "active"}, headers=admin["headers"])
    assert again.status_code == 200
    assert login(client, admin["slug"], agent["email"]).status_code == 200


def test_admins_cannot_change_themselves(client: TestClient, admin: dict[str, Any]) -> None:
    path = f"{API}/users/{admin['user_id']}"
    for body in ({"role": "agent"}, {"status": "disabled"}):
        assert client.patch(path, json=body, headers=admin["headers"]).status_code == 403


def test_update_validation_and_customers_are_not_managed_here(
    client: TestClient, admin: dict[str, Any]
) -> None:
    agent = staff_member(client, admin)
    path = f"{API}/users/{agent['user_id']}"
    headers = admin["headers"]
    assert client.patch(path, json={}, headers=headers).status_code == 422
    assert client.patch(path, json={"role": "customer"}, headers=headers).status_code == 422
    customer = client.post(
        f"{API}/auth/register",
        json={
            "org_slug": admin["slug"],
            "email": f"cust-{secrets.token_hex(4)}@example.test",
            "password": PASSWORD,
            "full_name": "Cara Customer",
        },
    ).json()
    response = client.patch(
        f"{API}/users/{customer['user_id']}", json={"role": "agent"}, headers=headers
    )
    assert response.status_code == 404


def test_concurrent_mutual_demotion_keeps_an_admin(
    client: TestClient, admin: dict[str, Any], urls: StackUrls
) -> None:
    other = staff_member(client, admin, "admin")
    requests = [
        (admin["headers"], other["user_id"]),
        (other["headers"], admin["user_id"]),
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(
            pool.map(
                lambda item: (
                    client.patch(
                        f"{API}/users/{item[1]}", json={"role": "agent"}, headers=item[0]
                    ).status_code
                ),
                requests,
            )
        )
    # Either order is possible; the loser is refused (409 under the lock, or 401 if its token
    # was already invalidated). Never both.
    assert statuses in ([200, 401], [200, 409])
    with as_owner(urls, admin["org_id"]) as conn:
        admins = scalar(
            conn,
            "SELECT count(*) FROM users u JOIN roles r ON r.id = u.role_id "
            "WHERE r.key = 'admin' AND u.status = 'active'",
        )
    assert admins == 1


@pytest.mark.anyio
async def test_the_last_active_admin_cannot_be_removed(
    client: TestClient, admin: dict[str, Any], database: Database
) -> None:
    # A caller that is not itself an active admin of the organisation (e.g. a future custom role
    # with users.manage) must still not be able to remove the last admin.
    context = TenantContext(
        organization_id=admin["org_id"],
        user_id=uuid.uuid4(),
        role="admin",
        session_id=uuid.uuid4(),
        permissions_version=1,
        permissions=frozenset({"users.manage"}),
    )
    async with database.sessionmaker() as session:
        service = UserManagementService(
            session,
            context,
            settings=auth_settings(),
            mailer=DisabledMailer(),
            clock=utc_now,
            client_ip=None,
        )
        with pytest.raises(LastAdminError):
            await service.update_user(admin["user_id"], role="agent", status=None)
        with pytest.raises(LastAdminError):
            await service.update_user(admin["user_id"], role=None, status="disabled")


# ---------------------------------------------------------------- roles, isolation, access


def test_roles_lists_system_roles_with_permissions(
    client: TestClient, admin: dict[str, Any]
) -> None:
    roles = {
        role["key"]: role for role in client.get(f"{API}/roles", headers=admin["headers"]).json()
    }
    assert set(roles) == {"customer", "agent", "admin"}
    assert all(role["is_system"] for role in roles.values())
    assert roles["customer"]["permissions"] == ["tickets.create", "tickets.read.own"]
    assert "users.manage" in roles["admin"]["permissions"]
    assert "users.manage" not in roles["agent"]["permissions"]


def test_other_organisations_users_and_invitations_are_invisible(client: TestClient) -> None:
    org_a, org_b = signup(client), signup(client)
    agent_a = staff_member(client, org_a)
    invitation_a = invite(client, org_a)
    headers_b = org_b["headers"]

    listed = client.get(f"{API}/users", headers=headers_b).json()["items"]
    assert str(agent_a["user_id"]) not in {item["id"] for item in listed}
    invitations = client.get(f"{API}/invitations", headers=headers_b).json()["items"]
    assert invitation_a["id"] not in {item["id"] for item in invitations}

    patch = client.patch(
        f"{API}/users/{agent_a['user_id']}", json={"status": "disabled"}, headers=headers_b
    )
    assert patch.status_code == 404
    delete = client.delete(f"{API}/invitations/{invitation_a['id']}", headers=headers_b)
    assert delete.status_code == 404
    # Still intact in organisation A.
    assert client.get(f"{API}/auth/me", headers=agent_a["headers"]).status_code == 200
    assert accept(client, token_of(invitation_a)).status_code == 201


def test_only_users_manage_may_call_the_endpoints(
    client: TestClient, admin: dict[str, Any]
) -> None:
    agent = staff_member(client, admin)
    customer = client.post(
        f"{API}/auth/register",
        json={
            "org_slug": admin["slug"],
            "email": f"cust-{secrets.token_hex(4)}@example.test",
            "password": PASSWORD,
            "full_name": "Cara Customer",
        },
    )
    calls = [
        ("GET", "/users", None),
        ("PATCH", f"/users/{agent['user_id']}", {"role": "admin"}),
        ("GET", "/roles", None),
        ("GET", "/invitations", None),
        ("POST", "/invitations", {"email": "z@example.test", "role": "agent"}),
        ("DELETE", f"/invitations/{uuid.uuid4()}", None),
    ]
    for headers, expected in ((agent["headers"], 403), (bearer(customer), 403), ({}, 401)):
        for method, path, body in calls:
            response = client.request(method, f"{API}{path}", json=body, headers=headers)
            assert response.status_code == expected, (method, path, response.status_code)


# ------------------------------------------------------------------- audit and secrecy


def test_audit_trail_without_tokens(
    client: TestClient,
    admin: dict[str, Any],
    urls: StackUrls,
    capsys: pytest.CaptureFixture[str],
) -> None:
    capsys.readouterr()
    invitation = invite(client, admin)
    token = token_of(invitation)
    accepted = accept(client, token)
    user_id = accepted.json()["user_id"]
    client.patch(f"{API}/users/{user_id}", json={"role": "admin"}, headers=admin["headers"])
    client.patch(f"{API}/users/{user_id}", json={"status": "disabled"}, headers=admin["headers"])
    revoked = invite(client, admin)
    client.delete(f"{API}/invitations/{revoked['id']}", headers=admin["headers"])

    with as_owner(urls, admin["org_id"]) as conn:
        rows = conn.execute(
            "SELECT action, metadata::text FROM audit_logs ORDER BY created_at, id"
        ).fetchall()
    actions = [action for action, _ in rows]
    for expected in (
        "organization_created",
        "user_invited",
        "invitation_accepted",
        "role_changed",
        "user_deactivated",
        "invitation_revoked",
    ):
        assert expected in actions
    everything = " ".join(metadata for _, metadata in rows)
    assert token not in everything
    assert token_of(revoked) not in everything
    output = capsys.readouterr()
    assert token not in output.out + output.err
    assert token_of(revoked) not in output.out + output.err
