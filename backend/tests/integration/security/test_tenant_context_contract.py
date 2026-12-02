"""The contracts future modules rely on: TenantDb, TenantRepository and the per-transaction scope.

* Every ``TenantRepository`` subclass in the application starts its queries filtered on the
  context's organisation (discovered automatically, so new repositories are covered).
* ``TenantDb`` hands an endpoint a session already bound to the caller's organisation.
* The organisation setting never outlives its transaction on a pooled connection.
"""

import importlib
import pkgutil
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import app.modules
from app.core.config import Settings
from app.core.database import Database
from app.core.repository import TenantRepository
from app.core.tenancy import TenantContext, TenantSession, bind_tenant
from app.main import create_app
from app.modules.auth.dependencies import CurrentContext, TenantDb
from tests.integration.security.registry import TABLES_BY_NAME, TableKind
from tests.integration.security.world import World


def application_repositories() -> list[type[TenantRepository[Any]]]:
    for module in pkgutil.walk_packages(app.modules.__path__, "app.modules."):
        importlib.import_module(module.name)
    found: list[type[TenantRepository[Any]]] = []
    pending = list(TenantRepository.__subclasses__())
    while pending:
        cls = pending.pop()
        pending.extend(cls.__subclasses__())
        if cls.__module__.startswith("app.") and "model" in cls.__dict__:
            found.append(cls)
    return sorted(found, key=lambda cls: cls.__qualname__)


REPOSITORIES = application_repositories()


def context_for(org: uuid.UUID) -> TenantContext:
    return TenantContext(org, uuid.uuid4(), "admin", uuid.uuid4(), 1, frozenset())


def test_the_application_has_repositories_to_check() -> None:
    assert len(REPOSITORIES) >= 2, REPOSITORIES  # users + invitations today


@pytest.mark.parametrize("repository", REPOSITORIES, ids=lambda cls: cls.__qualname__)
def test_every_repository_query_starts_scoped_to_the_context_organisation(
    repository: type[TenantRepository[Any]],
) -> None:
    table = repository.model.__table__.name
    declared = TABLES_BY_NAME.get(table)
    # Append-only tables (ticket messages and events) are tenant data too: same RLS scope.
    assert declared is not None and declared.kind in (TableKind.TENANT, TableKind.APPEND_ONLY), (
        f"{repository.__qualname__} reads {table!r}, which is not a declared tenant table"
    )
    org = uuid.uuid4()
    session = AsyncSession(sync_session_class=TenantSession)  # never connects: SQL is compiled
    statement = repository(session, context_for(org))._select()
    compiled = statement.compile()
    where = str(statement.whereclause)
    assert f"{table}.organization_id = :organization_id_1" in where, where
    assert compiled.params["organization_id_1"] == org


@pytest.fixture(scope="module")
def probe_client(security_settings: Settings) -> Iterator[TestClient]:
    """A separate app with one probe route that uses TenantDb exactly as a domain router would."""
    application: FastAPI = create_app(security_settings)

    @application.get("/_probe/tenant-db")
    async def probe(context: CurrentContext, db: TenantDb) -> dict[str, Any]:
        setting = await db.scalar(text("SELECT current_setting('app.org_id', true)"))
        users = (await db.execute(text("SELECT id FROM users"))).scalars().all()
        return {"setting": setting, "users": [str(user) for user in users]}

    with TestClient(application, base_url="https://testserver") as test_client:
        yield test_client


@pytest.mark.parametrize("org_label", ["a", "b"])
def test_tenant_db_is_bound_to_the_token_organisation_before_any_sql(
    org_label: str, probe_client: TestClient, world: World
) -> None:
    org, other = (world.a, world.b) if org_label == "a" else (world.b, world.a)
    body = probe_client.get("/_probe/tenant-db", headers=org.admin.headers).json()
    assert body["setting"] == str(org.id)
    users = {uuid.UUID(value) for value in body["users"]}
    assert org.admin.user_id in users  # positive control: raw SQL sees own rows
    assert not users & other.known_ids


@pytest.mark.anyio
async def test_scope_never_outlives_its_transaction_on_a_pooled_connection(
    single_connection_db: Database, world: World
) -> None:
    """Pool of one connection: A's transaction, then the raw connection, then B's session."""
    async with single_connection_db.sessionmaker() as session:
        bind_tenant(session, world.a.id)
        assert await session.scalar(text("SELECT count(*) FROM users")) >= 1
        await session.commit()
    async with single_connection_db.engine.connect() as connection:  # no TenantSession hook
        leftover = await connection.scalar(text("SELECT current_setting('app.org_id', true)"))
        assert leftover in (None, ""), f"organisation setting survived the transaction: {leftover}"
        assert await connection.scalar(text("SELECT count(*) FROM users")) == 0
    async with single_connection_db.sessionmaker() as session:
        bind_tenant(session, world.b.id)
        visible = set((await session.execute(text("SELECT id FROM users"))).scalars())
    assert world.b.admin.user_id in visible
    assert not visible & world.a.known_ids


@pytest.mark.anyio
async def test_a_rolled_back_transaction_leaves_no_scope_behind(
    single_connection_db: Database, world: World
) -> None:
    async with single_connection_db.sessionmaker() as session:
        bind_tenant(session, world.a.id)
        await session.scalar(text("SELECT 1"))
        await session.rollback()
    async with single_connection_db.engine.connect() as connection:
        leftover = await connection.scalar(text("SELECT current_setting('app.org_id', true)"))
    assert leftover in (None, "")
