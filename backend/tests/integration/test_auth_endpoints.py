"""P2-T3 auth endpoints over HTTP against the real database (RLS) and Redis."""

import secrets
import time
import uuid
from collections.abc import Callable, Iterator
from http.cookies import SimpleCookie
from typing import Any

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.modules.tickets.defaults import DEFAULT_CATEGORIES, reference_prefix
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app, scalar

pytestmark = pytest.mark.integration

PASSWORD = "violet kangaroo eats 7 lemons"
API = "/api/v1/auth"
XHR = {"X-Requested-With": "XMLHttpRequest"}
ClientFactory = Callable[..., TestClient]


def random_ip() -> str:
    return f"10.{secrets.randbelow(255)}.{secrets.randbelow(255)}.{secrets.randbelow(254) + 1}"


@pytest.fixture
def make_client(urls: StackUrls, migrated: None) -> Iterator[ClientFactory]:
    clients: list[TestClient] = []

    def factory(ip: str | None = None, **overrides: Any) -> TestClient:
        settings: dict[str, Any] = {
            "database_url": urls.app_db,
            "redis_url": urls.redis,
            "auth_rate_limit_per_minute": 1000,
            **overrides,
        }
        client = TestClient(
            create_app(auth_settings(**settings)),
            base_url="https://testserver",  # the refresh cookie is Secure
            raise_server_exceptions=False,
            client=(ip or random_ip(), 50000),
        )
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def client(make_client: ClientFactory) -> TestClient:
    return make_client()


def signup(client: TestClient, **overrides: Any) -> httpx.Response:
    slug = f"ep-{secrets.token_hex(5)}"
    body = {
        "organization_name": "Endpoint Co",
        "organization_slug": slug,
        "full_name": "Olive Owner",
        "email": f"owner@{slug}.test",
        "password": PASSWORD,
        **overrides,
    }
    return client.post(f"{API}/organizations", json=body)


def bearer(response: httpx.Response) -> dict[str, str]:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def refresh_cookie(response: httpx.Response) -> SimpleCookie:
    cookie: SimpleCookie = SimpleCookie()
    for header in response.headers.get_list("set-cookie"):
        cookie.load(header)
    return cookie


def without_request_id(response: httpx.Response) -> dict[str, Any]:
    body = dict(response.json())
    body.pop("request_id", None)
    return body


# ------------------------------------------------------------------------------- signup


def test_signup_creates_organisation_admin_and_session(client: TestClient) -> None:
    response = signup(client)

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"access_token", "token_type", "expires_in", "user_id", "organization_id"}
    assert body["token_type"] == "bearer"
    # The token's expiry is its issue time in whole seconds plus 900, and expires_in is counted
    # from when the response is built, rounded down. A slow runner can take over a second between
    # the two (CI saw 898), so allow a few seconds: the check is that the lifetime is 15 minutes.
    assert 890 <= body["expires_in"] <= 900
    assert response.headers["cache-control"] == "no-store"

    cookie = refresh_cookie(response)["resolveai_refresh"]
    assert cookie["httponly"] is True
    assert cookie["secure"] is True
    assert cookie["samesite"].lower() == "lax"
    assert cookie["path"] == "/api/v1/auth"
    # Never outlives the server-side session (7 days, minus the time since the session started).
    assert 7 * 24 * 3600 - 2 <= int(cookie["max-age"]) <= 7 * 24 * 3600
    assert cookie.value not in response.text  # the refresh token is never in the body

    me = client.get(f"{API}/me", headers=bearer(response))
    assert me.status_code == 200
    assert me.json()["user"]["role"] == "admin"
    assert len(me.json()["permissions"]) == 17
    assert me.json()["organization"]["id"] == body["organization_id"]


def test_signup_seeds_ticket_categories_and_numbering(client: TestClient, urls: StackUrls) -> None:
    """P3-T2 (D-P3T2-3, D-P3T2-4): in the signup transaction, the 8 default categories and the
    ticket sequence, whose prefix comes from the slug."""
    slug = f"seed-co-{secrets.token_hex(3)}"
    response = signup(client, organization_slug=slug, email=f"owner@{slug}.test")
    assert response.status_code == 201
    org = uuid.UUID(response.json()["organization_id"])
    with as_app(urls, org) as conn:
        keys = {row[0] for row in conn.execute("SELECT key FROM ticket_categories")}
        sequence = conn.execute("SELECT prefix, next_value FROM ticket_sequences").fetchall()
    assert keys == {key for key, _ in DEFAULT_CATEGORIES}
    assert sequence == [(reference_prefix(slug), 1)]
    assert sequence[0][0] == ("SEEDCO" + slug[-6:]).upper()[:10]


def test_signup_rejects_a_taken_slug(client: TestClient) -> None:
    first = signup(client)
    slug = client.get(f"{API}/me", headers=bearer(first)).json()["organization"]["slug"]
    second = signup(client, organization_slug=slug)
    assert second.status_code == 409
    assert second.json()["type"].endswith("#conflict")


@pytest.mark.parametrize(
    ("overrides", "location"),
    [
        ({"password": "q1w2e3r4t5y6"}, ["body", "password"]),  # gitleaks:allow
        ({"password": "short"}, ["body", "password"]),
        ({"organization_slug": "Not Valid!"}, ["body", "organization_slug"]),
        ({"email": "not-an-email"}, ["body", "email"]),
        ({"role": "superuser"}, ["body", "role"]),  # unknown fields are rejected
    ],
)
def test_signup_validation(
    client: TestClient, overrides: dict[str, str], location: list[str]
) -> None:
    response = signup(client, **overrides)
    assert response.status_code == 422
    assert location in [error["loc"] for error in response.json()["errors"]]
    for value in overrides.values():
        assert value not in response.text  # rejected input is never echoed


def test_signup_can_be_disabled(make_client: ClientFactory) -> None:
    response = signup(make_client(org_signup_enabled=False))
    assert response.status_code == 404


# --------------------------------------------------------------------------- registration


@pytest.fixture
def org(client: TestClient) -> dict[str, str]:
    response = signup(client)
    me = client.get(f"{API}/me", headers=bearer(response)).json()
    return {"slug": me["organization"]["slug"], "id": me["organization"]["id"]}


def register(client: TestClient, slug: str, **overrides: Any) -> httpx.Response:
    body = {
        "org_slug": slug,
        "email": f"cust-{secrets.token_hex(4)}@example.test",
        "password": PASSWORD,
        "full_name": "Cara Customer",
        **overrides,
    }
    return client.post(f"{API}/register", json=body)


def test_customer_registration(client: TestClient, urls: StackUrls, org: dict[str, str]) -> None:
    response = register(client, org["slug"], email="New.Customer@Example.test")
    assert response.status_code == 201
    me = client.get(f"{API}/me", headers=bearer(response)).json()
    assert me["user"]["role"] == "customer"
    assert me["permissions"] == ["tickets.create", "tickets.read.own"]
    with as_app(urls, uuid.UUID(org["id"])) as conn:
        linked = scalar(
            conn, "SELECT user_id FROM customers WHERE email = 'new.customer@example.test'"
        )
    assert str(linked) == me["user"]["id"]


def test_registration_links_an_imported_customer_profile(
    client: TestClient, urls: StackUrls, org: dict[str, str]
) -> None:
    org_id = uuid.UUID(org["id"])
    with as_app(urls, org_id) as conn:
        conn.execute(
            "INSERT INTO customers (id, organization_id, email, external_ref) "
            "VALUES (gen_random_uuid(), %s, 'imported@example.test', 'CRM-42')",
            (org_id,),
        )
    response = register(client, org["slug"], email="imported@example.test")
    assert response.status_code == 201
    with as_app(urls, org_id) as conn:
        rows = conn.execute(
            "SELECT external_ref, user_id IS NOT NULL FROM customers "
            "WHERE email = 'imported@example.test'"
        ).fetchall()
    assert rows == [("CRM-42", True)]  # linked, not duplicated


def test_registration_conflicts_and_unknown_organisation(
    client: TestClient, org: dict[str, str]
) -> None:
    email = f"dup-{secrets.token_hex(4)}@example.test"
    assert register(client, org["slug"], email=email).status_code == 201
    assert register(client, org["slug"], email=email.upper()).status_code == 409
    assert register(client, "no-such-org-here").status_code == 404
    weak = register(client, org["slug"], password="1qaz2wsx3edc")  # gitleaks:allow
    assert weak.status_code == 422
    assert weak.json()["errors"][0]["loc"] == ["body", "password"]


def test_tenant_cannot_be_chosen_through_the_body(client: TestClient, org: dict[str, str]) -> None:
    response = client.post(
        f"{API}/register",
        json={
            "org_slug": org["slug"],
            "organization_id": str(uuid.uuid4()),
            "email": "x@example.test",
            "password": PASSWORD,
            "full_name": "X",
        },
    )
    assert response.status_code == 422  # unknown field; the tenant comes from the slug only


# ----------------------------------------------------------------------------------- login


def login(client: TestClient, slug: str, email: str, password: str = PASSWORD) -> httpx.Response:
    return client.post(
        f"{API}/login", json={"org_slug": slug, "email": email, "password": password}
    )


@pytest.fixture
def account(client: TestClient, org: dict[str, str]) -> dict[str, str]:
    email = f"login-{secrets.token_hex(4)}@example.test"
    assert register(client, org["slug"], email=email).status_code == 201
    return {"slug": org["slug"], "email": email}


def test_login_success(client: TestClient, account: dict[str, str]) -> None:
    response = login(client, account["slug"], account["email"])
    assert response.status_code == 200
    assert "resolveai_refresh" in refresh_cookie(response)
    assert client.get(f"{API}/me", headers=bearer(response)).status_code == 200


def test_login_failures_are_indistinguishable(
    make_client: ClientFactory, account: dict[str, str]
) -> None:
    attempts = [
        (account["slug"], account["email"], "wrong password here"),
        (account["slug"], "nobody@example.test", PASSWORD),
        ("no-such-organisation", account["email"], PASSWORD),
        ("!!", "not even an email", PASSWORD),
    ]
    bodies = []
    for slug, email, password in attempts:
        response = login(make_client(), slug, email, password)  # fresh IP each: no throttling
        assert response.status_code == 401
        bodies.append(without_request_id(response))
    assert all(body == bodies[0] for body in bodies)


def test_login_throttling_returns_retry_after(
    make_client: ClientFactory, account: dict[str, str]
) -> None:
    client = make_client()
    for _ in range(5):
        assert login(client, account["slug"], account["email"], "guess guess").status_code == 401
    blocked = login(client, account["slug"], account["email"])  # correct password
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["retry-after"]) <= 30


def wait_for_fresh_rate_window(margin: float = 2.0) -> None:
    """The limiter counts in fixed calendar minutes; the test's requests must not straddle one."""
    remaining = 60 - time.time() % 60
    if remaining < margin:
        time.sleep(remaining + 0.05)


def test_public_auth_endpoints_are_rate_limited_per_ip(make_client: ClientFactory) -> None:
    wait_for_fresh_rate_window()
    client = make_client(auth_rate_limit_per_minute=3)
    codes = [login(client, "acme", "a@example.test", "x").status_code for _ in range(4)]
    assert codes == [401, 401, 401, 429]
    last = login(client, "acme", "a@example.test", "x")
    assert last.status_code == 429
    assert 1 <= int(last.headers["retry-after"]) <= 60
    assert (
        login(make_client(auth_rate_limit_per_minute=3), "acme", "a@x.test", "x").status_code == 401
    )


# ------------------------------------------------------------------------- refresh / logout


def test_refresh_rotates_the_cookie(client: TestClient, account: dict[str, str]) -> None:
    first = login(client, account["slug"], account["email"])
    old = refresh_cookie(first)["resolveai_refresh"].value

    response = client.post(f"{API}/refresh", headers=XHR)

    assert response.status_code == 200
    new = refresh_cookie(response)["resolveai_refresh"].value
    assert new != old
    assert client.get(f"{API}/me", headers=bearer(response)).status_code == 200


def test_refresh_requires_the_csrf_header(client: TestClient, account: dict[str, str]) -> None:
    login(client, account["slug"], account["email"])
    response = client.post(f"{API}/refresh")
    assert response.status_code == 403
    assert client.post(f"{API}/refresh", headers={"X-Requested-With": "fetch"}).status_code == 403


def test_refresh_without_cookie_is_401_and_clears_it(client: TestClient) -> None:
    response = client.post(f"{API}/refresh", headers=XHR)
    assert response.status_code == 401
    assert refresh_cookie(response)["resolveai_refresh"]["max-age"] == "0"


def test_replaying_a_rotated_cookie_revokes_the_session(
    client: TestClient, account: dict[str, str]
) -> None:
    first = login(client, account["slug"], account["email"])
    old = refresh_cookie(first)["resolveai_refresh"].value
    rotated = client.post(f"{API}/refresh", headers=XHR)
    assert rotated.status_code == 200

    client.cookies.clear()
    replay = client.post(f"{API}/refresh", headers={**XHR, "Cookie": f"resolveai_refresh={old}"})
    assert replay.status_code == 401
    # The legitimate (rotated) session is gone too: reuse detection revoked the family.
    assert client.get(f"{API}/me", headers=bearer(rotated)).status_code == 401


def test_logout_revokes_the_session_and_clears_the_cookie(
    client: TestClient, account: dict[str, str]
) -> None:
    session = login(client, account["slug"], account["email"])
    response = client.post(f"{API}/logout", headers=XHR)

    assert response.status_code == 204
    assert refresh_cookie(response)["resolveai_refresh"]["max-age"] == "0"
    # Immediate: the 15-minute access token stops working because its session is revoked.
    assert client.get(f"{API}/me", headers=bearer(session)).status_code == 401
    assert client.post(f"{API}/refresh", headers=XHR).status_code == 401
    assert client.post(f"{API}/logout", headers=XHR).status_code == 204  # idempotent
    assert client.post(f"{API}/logout").status_code == 403  # still CSRF-protected


# ----------------------------------------------------------------------------------- /me


@pytest.mark.parametrize(
    "authorization",
    [None, "", "Bearer", "Bearer ", "Basic dXNlcjpwYXNz", "Bearer not.a.jwt", "Token abc"],
)
def test_me_requires_a_valid_bearer_token(client: TestClient, authorization: str | None) -> None:
    headers = {"Authorization": authorization} if authorization is not None else {}
    response = client.get(f"{API}/me", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer error="invalid_token"'


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE users SET status = 'disabled' WHERE id = %s",
        "UPDATE users SET permissions_version = permissions_version + 1 WHERE id = %s",
        "UPDATE users SET role_id = (SELECT id FROM roles WHERE key = 'agent' "
        "AND organization_id IS NULL) WHERE id = %s",
    ],
    ids=["disabled", "permissions-version", "role-change"],
)
def test_access_token_stops_working_after_account_changes(
    client: TestClient, urls: StackUrls, org: dict[str, str], change: str
) -> None:
    response = register(client, org["slug"])
    assert client.get(f"{API}/me", headers=bearer(response)).status_code == 200
    with as_app(urls, uuid.UUID(org["id"])) as conn:
        conn.execute(change, (uuid.UUID(response.json()["user_id"]),))
    assert client.get(f"{API}/me", headers=bearer(response)).status_code == 401


def test_me_is_scoped_to_the_token_organisation(client: TestClient) -> None:
    a, b = signup(client), signup(client)
    me_a = client.get(f"{API}/me", headers=bearer(a)).json()
    me_b = client.get(f"{API}/me", headers=bearer(b)).json()
    assert me_a["organization"]["id"] == a.json()["organization_id"]
    assert me_b["organization"]["id"] == b.json()["organization_id"]
    assert me_a["organization"]["id"] != me_b["organization"]["id"]


# ------------------------------------------------------------------------ proxies, config


def audit_ips(urls: StackUrls, org_id: str, action: str) -> list[str]:
    with as_app(urls, uuid.UUID(org_id)) as conn:
        rows = conn.execute(
            "SELECT host(ip) FROM audit_logs WHERE action = %s ORDER BY created_at", (action,)
        ).fetchall()
    return [row[0] for row in rows]


def test_forwarded_for_is_used_only_from_trusted_proxies(
    make_client: ClientFactory, urls: StackUrls
) -> None:
    untrusted = make_client(ip="203.0.113.50", trusted_proxies="10.0.0.0/8")
    spoofed = signup(untrusted, **{})  # no header
    org = spoofed.json()["organization_id"]
    assert audit_ips(urls, org, "organization_created") == ["203.0.113.50"]

    forged = untrusted.post(
        f"{API}/organizations",
        json={
            "organization_name": "F",
            "organization_slug": f"ep-{secrets.token_hex(5)}",
            "full_name": "F",
            "email": "f@example.test",
            "password": PASSWORD,
        },
        headers={"X-Forwarded-For": "198.51.100.66"},
    )
    assert audit_ips(urls, forged.json()["organization_id"], "organization_created") == [
        "203.0.113.50"  # the forged header is ignored: the peer is not a trusted proxy
    ]

    proxied = make_client(ip="10.1.2.3", trusted_proxies="10.0.0.0/8").post(
        f"{API}/organizations",
        json={
            "organization_name": "P",
            "organization_slug": f"ep-{secrets.token_hex(5)}",
            "full_name": "P",
            "email": "p@example.test",
            "password": PASSWORD,
        },
        headers={"X-Forwarded-For": "1.1.1.1, 198.51.100.77"},
    )
    assert audit_ips(urls, proxied.json()["organization_id"], "organization_created") == [
        "198.51.100.77"
    ]


def test_auth_is_unavailable_without_a_jwt_secret(urls: StackUrls, migrated: None) -> None:
    from tests.conftest import make_settings

    app = create_app(make_settings(database_url=urls.app_db, redis_url=urls.redis))
    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as client:
        response = client.post(
            f"{API}/login", json={"org_slug": "x", "email": "a@b.c", "password": "p"}
        )
    assert response.status_code == 503


def test_no_secret_appears_in_logs(
    make_client: ClientFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    client = make_client(log_json=True)
    capsys.readouterr()
    created = signup(client)
    slug = client.get(f"{API}/me", headers=bearer(created)).json()["organization"]["slug"]
    cookie = refresh_cookie(created)["resolveai_refresh"].value
    login(client, slug, "nobody@example.test", "a wrong secret attempt")
    refreshed = client.post(f"{API}/refresh", headers=XHR)
    client.post(f"{API}/logout", headers=XHR)

    output = capsys.readouterr()
    logged = output.out + output.err
    assert '"event": "request_completed"' in logged  # the capture works
    for secret in (
        PASSWORD,
        "a wrong secret attempt",
        cookie,
        created.json()["access_token"],
        refreshed.json()["access_token"],
        refresh_cookie(refreshed)["resolveai_refresh"].value,
        f"owner@{slug}.test",
    ):
        assert secret not in logged
