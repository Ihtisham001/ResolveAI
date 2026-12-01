"""Fixtures for tests against the real PostgreSQL and Redis of the local Docker stack.

Run with infra/scripts/test-backend.sh, which provides the URLs below. The tests:
* use the separate ``resolveai_test`` database and Redis db 15, never development data
  (they refuse to run against a database whose name does not end in ``_test``);
* connect as the runtime app role, and as the owner role only for migrations/fixtures.
"""

import os
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from app.core.database import Database
from app.core.tenancy import tenant_rls_statements

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROBE_TABLE = "_tenant_probe"


@dataclass(frozen=True)
class StackUrls:
    app_db: str
    owner_db: str
    redis: str


def _missing_integration(reason: str) -> None:
    if os.environ.get("RESOLVEAI_REQUIRE_INTEGRATION_TESTS") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


@pytest.fixture(scope="session")
def urls() -> StackUrls:
    names = (
        "RESOLVEAI_TEST_DATABASE_URL",
        "RESOLVEAI_TEST_MIGRATION_DATABASE_URL",
        "RESOLVEAI_TEST_REDIS_URL",
    )
    missing = [name for name in names if not os.environ.get(name)]
    if missing:
        _missing_integration(f"{', '.join(missing)} not set: run infra/scripts/test-backend.sh")
    found = StackUrls(*(os.environ[name] for name in names))
    for url in (found.app_db, found.owner_db):
        database = make_url(url).database or ""
        if not database.endswith("_test"):
            pytest.fail(f"refusing to run integration tests against non-test database {database!r}")
    return found


@dataclass(frozen=True)
class Mailpit:
    smtp_port: int
    api_url: str


@pytest.fixture(scope="session")
def mailpit() -> Mailpit:
    """The stack's Mailpit: send over SMTP, read what arrived through its HTTP API."""
    names = ("RESOLVEAI_TEST_SMTP_PORT", "RESOLVEAI_TEST_MAILPIT_URL")
    missing = [name for name in names if not os.environ.get(name)]
    if missing:
        _missing_integration(f"{', '.join(missing)} not set: run infra/scripts/test-backend.sh")
    return Mailpit(int(os.environ[names[0]]), os.environ[names[1]].rstrip("/"))


@pytest.fixture(autouse=True)
def _integration_environment(urls: StackUrls) -> None:
    """Every test in this package requires the stack (skips or fails clearly otherwise)."""


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def libpq_dsn(url: str) -> str:
    """SQLAlchemy URL -> plain libpq DSN for direct psycopg connections."""
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


def alembic_config(database_url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    config.attributes["database_url"] = database_url
    config.attributes["configure_logger"] = False
    return config


def reset_migrations(urls: StackUrls) -> None:
    """Return the test database to a never-migrated state.

    Downgrades every revision, then drops ``alembic_version`` itself, so the next upgrade
    re-creates it exactly as on a brand-new database. Without this the table would survive from
    earlier test runs, and anything the first migration does to it (e.g. the REVOKE in 0001) would
    only be exercised on the very first run.
    """
    config = alembic_config(urls.owner_db)
    with psycopg.connect(libpq_dsn(urls.owner_db), autocommit=True) as conn:
        has_version_table = conn.execute(
            "SELECT to_regclass('public.alembic_version') IS NOT NULL"
        ).fetchone()
    if has_version_table and has_version_table[0]:
        command.downgrade(config, "base")
    with psycopg.connect(libpq_dsn(urls.owner_db), autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS alembic_version")


@pytest.fixture(scope="session")
def migrated(urls: StackUrls) -> None:
    """Migrate the test database from scratch once per test session."""
    reset_migrations(urls)
    command.upgrade(alembic_config(urls.owner_db), "head")


@pytest.fixture(scope="session")
def probe_table(migrated: None, urls: StackUrls) -> Iterator[str]:
    """A throwaway tenant table, created by the OWNER exactly as future migrations will be."""
    with psycopg.connect(libpq_dsn(urls.owner_db), autocommit=True) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {PROBE_TABLE}")
        conn.execute(
            f"CREATE TABLE {PROBE_TABLE} (id bigserial PRIMARY KEY, "
            "organization_id uuid NOT NULL, note text NOT NULL)"
        )
        for statement in tenant_rls_statements(PROBE_TABLE):
            conn.execute(statement)
    yield PROBE_TABLE
    with psycopg.connect(libpq_dsn(urls.owner_db), autocommit=True) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {PROBE_TABLE}")


@pytest.fixture
async def database(urls: StackUrls) -> AsyncIterator[Database]:
    db = Database(urls.app_db)
    yield db
    await db.dispose()


@pytest.fixture
async def single_connection_db(urls: StackUrls) -> AsyncIterator[Database]:
    """Pool with exactly one connection: every session reuses the same server connection."""
    db = Database(urls.app_db, pool_size=1, max_overflow=0)
    yield db
    await db.dispose()


def new_org() -> uuid.UUID:
    return uuid.uuid4()
