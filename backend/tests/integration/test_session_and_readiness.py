"""Request-scoped sessions (commit/rollback boundaries) and readiness against real services."""

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import DbSession
from app.core.tenancy import bind_tenant
from app.main import create_app
from tests.conftest import make_settings
from tests.integration.conftest import StackUrls, libpq_dsn, new_org

pytestmark = pytest.mark.integration


def count_for(urls: StackUrls, org: uuid.UUID, table: str) -> int:
    with psycopg.connect(libpq_dsn(urls.app_db)) as conn:
        conn.execute("SELECT set_config('app.org_id', %s, true)", (str(org),))
        row = conn.execute(f"SELECT count(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


@pytest.fixture
def app(urls: StackUrls, probe_table: str) -> FastAPI:
    application = create_app(make_settings(database_url=urls.app_db, redis_url=urls.redis))

    async def add(session: AsyncSession, org: uuid.UUID, note: str) -> None:
        bind_tenant(session, org)
        await session.execute(
            text(f"INSERT INTO {probe_table} (organization_id, note) VALUES (:org, :note)"),
            {"org": org, "note": note},
        )

    @application.post("/_test/{org}/ok")
    async def ok(org: uuid.UUID, session: DbSession) -> dict[str, str]:
        await add(session, org, "committed")
        return {"result": "ok"}

    @application.post("/_test/{org}/fail")
    async def fail(org: uuid.UUID, session: DbSession) -> None:
        await add(session, org, "must-roll-back")
        raise RuntimeError("failure after write")

    @application.get("/_test/whoami")
    async def whoami(session: DbSession) -> dict[str, str | None]:
        row = (
            await session.execute(text("SELECT current_user, current_setting('app.org_id', true)"))
        ).one()
        return {"user": row[0], "org": row[1]}

    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_successful_request_commits(client: TestClient, urls: StackUrls, probe_table: str) -> None:
    org = new_org()
    response = client.post(f"/_test/{org}/ok")

    assert response.status_code == 200
    assert count_for(urls, org, probe_table) == 1


def test_failed_request_rolls_back(client: TestClient, urls: StackUrls, probe_table: str) -> None:
    org = new_org()
    response = client.post(f"/_test/{org}/fail")

    assert response.status_code == 500
    assert count_for(urls, org, probe_table) == 0


def test_commit_failure_is_reported_as_error_not_success(
    client: TestClient, urls: StackUrls, probe_table: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commit happens before the response is sent, so a failing commit cannot return 200."""

    async def failing_commit(self: AsyncSession) -> None:
        raise RuntimeError("commit failed")

    monkeypatch.setattr(AsyncSession, "commit", failing_commit)
    org = new_org()
    response = client.post(f"/_test/{org}/ok")

    assert response.status_code == 500
    monkeypatch.undo()
    assert count_for(urls, org, probe_table) == 0


def test_requests_use_app_role_and_start_without_organisation(client: TestClient) -> None:
    for _ in range(3):  # several requests over pooled connections
        assert client.get("/_test/whoami").json() == {"user": "resolveai_app", "org": ""}


def test_readiness_ok_with_real_database_and_redis(urls: StackUrls) -> None:
    app = create_app(make_settings(database_url=urls.app_db, redis_url=urls.redis))
    with TestClient(app) as client:
        response = client.get("/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    for name in ("database", "redis"):
        assert body["checks"][name]["status"] == "ok"
        assert body["checks"][name]["latency_ms"] >= 0
