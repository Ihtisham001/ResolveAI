"""P2-T4 over HTTP and against the real database: require(), TenantDb and TenantRepository.

The routes under ``/_test`` exist only in this test's app. They use the dependencies exactly as
domain routers will.
"""

import secrets
import uuid
from collections.abc import Iterator
from typing import Any

import httpx2 as httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.core.database import Database
from app.core.errors import ConflictError
from app.core.repository import TenantRepository
from app.core.tenancy import TenantContext
from app.main import create_app
from app.modules.auth.dependencies import CurrentContext, TenantDb, require
from app.modules.auth.permissions import PERMISSIONS
from app.modules.customers.models import Customer
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app, as_owner, create_org, scalar, system_role

pytestmark = pytest.mark.integration

PASSWORD = "violet kangaroo eats 7 lemons"
API = "/api/v1/auth"

# SECURITY_DESIGN.md §3, written out independently of the migration that seeds it.
AGENT = {
    "tickets.read.all",
    "tickets.update",
    "tickets.assign.self",
    "tickets.escalate",
    "messages.internal",
    "ai.view",
    "ai.suggest_reply",
    "kb.read",
}
EXPECTED: dict[str, set[str]] = {
    "customer": {"tickets.create", "tickets.read.own"},
    "agent": AGENT,
    "admin": AGENT
    | {
        "tickets.assign.any",
        "kb.manage",
        "analytics.view",
        "insights.view",
        "users.manage",
        "settings.manage",
        "imports.manage",
        "audit.view",
        "ml.view",
    },
}


class CustomerRepository(TenantRepository[Customer]):
    model = Customer

    async def all(self) -> list[Customer]:
        return list(await self._all(self._select()))


def add_test_routes(app: FastAPI) -> None:
    async def ok(context: CurrentContext) -> dict[str, str]:
        return {"role": context.role}

    for key in sorted(PERMISSIONS):
        app.add_api_route(f"/_test/perm/{key}", ok, dependencies=[require(key)])

    @app.get("/_test/tenant")
    async def tenant(context: CurrentContext, db: TenantDb) -> dict[str, Any]:
        setting = await db.scalar(text("SELECT current_setting('app.org_id', true)"))
        return {"setting": setting, "organization_id": str(context.organization_id)}

    @app.get("/_test/customers")
    async def list_customers(context: CurrentContext, db: TenantDb) -> list[str]:
        return [str(c.id) for c in await CustomerRepository(db, context).all()]

    @app.get("/_test/customers/{customer_id}")
    async def get_customer(
        customer_id: uuid.UUID, context: CurrentContext, db: TenantDb
    ) -> dict[str, str]:
        customer = await CustomerRepository(db, context).get_or_404(customer_id)
        return {"id": str(customer.id), "organization_id": str(customer.organization_id)}

    @app.post("/_test/customers", status_code=201)
    async def add_customer(context: CurrentContext, db: TenantDb, fail: bool = False) -> str:
        customer = CustomerRepository(db, context).add(
            Customer(email=f"c-{secrets.token_hex(4)}@example.test")
        )
        await db.flush()
        if fail:
            raise ConflictError("rolled back on purpose")
        return str(customer.id)


@pytest.fixture(scope="module")
def client(urls: StackUrls, migrated: None) -> Iterator[TestClient]:
    settings = auth_settings(
        database_url=urls.app_db, redis_url=urls.redis, auth_rate_limit_per_minute=10_000
    )
    app = create_app(settings)
    add_test_routes(app)
    with TestClient(
        app, base_url="https://testserver", raise_server_exceptions=False
    ) as test_client:
        yield test_client


def bearer(response: httpx.Response) -> dict[str, str]:
    assert response.status_code in (200, 201), response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def signup(client: TestClient) -> tuple[str, uuid.UUID, dict[str, str]]:
    slug = f"p24-{secrets.token_hex(5)}"
    response = client.post(
        f"{API}/organizations",
        json={
            "organization_name": "Permission Co",
            "organization_slug": slug,
            "full_name": "Ada Admin",
            "email": f"admin@{slug}.test",
            "password": PASSWORD,
        },
    )
    return slug, uuid.UUID(response.json()["organization_id"]), bearer(response)


def register(client: TestClient, slug: str) -> tuple[str, httpx.Response]:
    email = f"user-{secrets.token_hex(4)}@example.test"
    response = client.post(
        f"{API}/register",
        json={"org_slug": slug, "email": email, "password": PASSWORD, "full_name": "Cy User"},
    )
    return email, response


@pytest.fixture(scope="module")
def tenant(client: TestClient, urls: StackUrls) -> dict[str, Any]:
    """One organisation with an admin, an agent and a customer, each holding an access token."""
    slug, org_id, admin = signup(client)
    _, customer = register(client, slug)
    agent_email, _ = register(client, slug)
    with as_app(urls, org_id) as conn:
        conn.execute(
            "UPDATE users SET role_id = %s, permissions_version = permissions_version + 1 "
            "WHERE email = %s",
            (system_role(conn, "agent"), agent_email),
        )
    agent = client.post(
        f"{API}/login", json={"org_slug": slug, "email": agent_email, "password": PASSWORD}
    )
    return {
        "slug": slug,
        "org_id": org_id,
        "tokens": {"admin": admin, "agent": bearer(agent), "customer": bearer(customer)},
    }


# ------------------------------------------------------------------------- permission matrix


@pytest.mark.parametrize("role", ["customer", "agent", "admin"])
def test_every_permission_route_matches_the_role_matrix(
    client: TestClient, tenant: dict[str, Any], role: str
) -> None:
    headers = tenant["tokens"][role]
    allowed = {
        key
        for key in PERMISSIONS
        if client.get(f"/_test/perm/{key}", headers=headers).status_code == 200
    }
    denied = {
        key
        for key in PERMISSIONS
        if client.get(f"/_test/perm/{key}", headers=headers).status_code == 403
    }
    assert allowed == EXPECTED[role]
    assert denied == PERMISSIONS - EXPECTED[role]


@pytest.mark.parametrize("role", ["customer", "agent", "admin"])
def test_me_lists_the_role_permissions(
    client: TestClient, tenant: dict[str, Any], role: str
) -> None:
    me = client.get(f"{API}/me", headers=tenant["tokens"][role]).json()
    assert me["user"]["role"] == role
    assert set(me["permissions"]) == EXPECTED[role]


def test_permission_catalogue_matches_the_database(urls: StackUrls, migrated: None) -> None:
    with as_owner(urls) as conn:
        keys = {row[0] for row in conn.execute("SELECT key FROM permissions").fetchall()}
    assert keys == PERMISSIONS


def test_no_or_bad_token_is_401_not_403(client: TestClient) -> None:
    for headers in ({}, {"Authorization": "Bearer not-a-jwt"}, {"Authorization": "Basic abc"}):
        response = client.get("/_test/perm/users.manage", headers=headers)
        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Bearer")


def test_a_demoted_user_loses_permissions_immediately(
    client: TestClient, tenant: dict[str, Any], urls: StackUrls
) -> None:
    email, _ = register(client, tenant["slug"])
    with as_app(urls, tenant["org_id"]) as conn:
        conn.execute(
            "UPDATE users SET role_id = %s, permissions_version = permissions_version + 1 "
            "WHERE email = %s",
            (system_role(conn, "agent"), email),
        )
    agent = bearer(
        client.post(
            f"{API}/login", json={"org_slug": tenant["slug"], "email": email, "password": PASSWORD}
        )
    )
    assert client.get("/_test/perm/kb.read", headers=agent).status_code == 200
    with as_app(urls, tenant["org_id"]) as conn:
        conn.execute(
            "UPDATE users SET role_id = %s, permissions_version = permissions_version + 1 "
            "WHERE email = %s",
            (system_role(conn, "customer"), email),
        )
    # The 15-minute token is still unexpired, but it no longer matches the database.
    assert client.get("/_test/perm/kb.read", headers=agent).status_code == 401


# ---------------------------------------------------------------------------- tenant context


def test_tenant_session_is_bound_to_the_token_organisation(
    client: TestClient, tenant: dict[str, Any]
) -> None:
    for role in ("admin", "agent", "customer"):
        body = client.get("/_test/tenant", headers=tenant["tokens"][role]).json()
        assert body == {"setting": str(tenant["org_id"]), "organization_id": str(tenant["org_id"])}


def test_another_organisations_resource_is_404_and_never_listed(client: TestClient) -> None:
    _, org_a, admin_a = signup(client)
    _, org_b, admin_b = signup(client)
    customer_a = client.post("/_test/customers", headers=admin_a).json()

    own = client.get(f"/_test/customers/{customer_a}", headers=admin_a)
    assert own.status_code == 200
    assert own.json()["organization_id"] == str(org_a)

    other = client.get(f"/_test/customers/{customer_a}", headers=admin_b)
    assert other.status_code == 404
    missing = client.get(f"/_test/customers/{uuid.uuid4()}", headers=admin_b)
    assert other.json()["type"] == missing.json()["type"]  # foreign == non-existent

    assert customer_a not in client.get("/_test/customers", headers=admin_b).json()
    assert customer_a in client.get("/_test/customers", headers=admin_a).json()
    assert org_a != org_b


def test_writes_land_in_the_token_organisation(client: TestClient, urls: StackUrls) -> None:
    _, org_id, admin = signup(client)
    created = client.post("/_test/customers", headers=admin)
    assert created.status_code == 201
    with as_owner(urls, org_id) as conn:  # the owner is under FORCE RLS too
        owner = scalar(
            conn,
            "SELECT organization_id FROM customers WHERE id = %s",
            (uuid.UUID(created.json()),),
        )
    assert owner == org_id


def test_a_failed_request_rolls_its_writes_back(client: TestClient, urls: StackUrls) -> None:
    _, org_id, admin = signup(client)

    def count() -> int:
        with as_owner(urls, org_id) as conn:
            value = scalar(conn, "SELECT count(*) FROM customers")
        assert isinstance(value, int)
        return value

    before = count()
    assert client.post("/_test/customers?fail=true", headers=admin).status_code == 409
    assert count() == before
    assert client.post("/_test/customers", headers=admin).status_code == 201  # control
    assert count() == before + 1


# ------------------------------------------------------------------- repository vs database


def context_for(org_id: uuid.UUID) -> TenantContext:
    return TenantContext(
        organization_id=org_id,
        user_id=uuid.uuid4(),
        role="admin",
        session_id=uuid.uuid4(),
        permissions_version=1,
        permissions=frozenset(),
    )


@pytest.mark.anyio
async def test_repository_only_sees_its_organisation(
    database: Database, urls: StackUrls, migrated: None
) -> None:
    org_a, org_b = create_org(urls, "repo-a"), create_org(urls, "repo-b")
    async with database.sessionmaker() as session:
        repository = CustomerRepository(session, context_for(org_a.id))
        assert (await repository.get(org_a.customer_id)) is not None
        assert (await repository.get(org_b.customer_id)) is None
        ids = {c.id for c in await repository.all()}
        assert org_a.customer_id in ids
        assert org_b.customer_id not in ids


@pytest.mark.anyio
async def test_rls_still_applies_when_a_query_skips_the_repository_filter(
    database: Database, urls: StackUrls, migrated: None
) -> None:
    org_a, org_b = create_org(urls, "rls-a"), create_org(urls, "rls-b")
    async with database.sessionmaker() as session:
        CustomerRepository(session, context_for(org_a.id))  # binds the session to org A
        unfiltered = select(Customer.id).where(Customer.id == org_b.customer_id)
        assert (await session.execute(unfiltered)).first() is None
