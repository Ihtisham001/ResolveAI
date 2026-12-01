"""Database, tenancy and readiness behaviour that needs no running database."""

import uuid
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text

from app.core.config import Environment, Settings
from app.core.database import DbSession
from app.core.tenancy import tenant_rls_statements
from tests.conftest import make_settings

UNREACHABLE_DB = "postgresql+psycopg://someone:supersecretpw123@127.0.0.1:1/nowhere"
UNREACHABLE_REDIS = "redis://127.0.0.1:1/0"


def test_database_urls_are_secret() -> None:
    settings = make_settings(database_url=UNREACHABLE_DB, migration_database_url=UNREACHABLE_DB)

    assert isinstance(settings.database_url, SecretStr)
    assert "supersecretpw123" not in repr(settings)
    assert "supersecretpw123" not in str(settings.model_dump())


def test_production_requires_database_url() -> None:
    with pytest.raises(ValueError, match="RESOLVEAI_DATABASE_URL is required in production"):
        Settings(_env_file=None, environment=Environment.PRODUCTION)


def test_rls_statements_force_policy_and_fail_closed() -> None:
    statements = tenant_rls_statements("tickets")

    assert statements[0] == "ALTER TABLE tickets ENABLE ROW LEVEL SECURITY"
    assert statements[1] == "ALTER TABLE tickets FORCE ROW LEVEL SECURITY"
    expected_scope = "organization_id = NULLIF(current_setting('app.org_id', true), '')::uuid"
    assert f"USING ({expected_scope})" in statements[2]
    assert f"WITH CHECK ({expected_scope})" in statements[2]


@pytest.mark.parametrize("bad", ["Tickets", "t; DROP TABLE x", "1abc", "a" * 64, ""])
def test_rls_statements_reject_unsafe_identifiers(bad: str) -> None:
    with pytest.raises(ValueError, match="invalid SQL identifier"):
        tenant_rls_statements(bad)


def test_readiness_reports_not_configured_database(
    client_factory: Callable[..., TestClient],
) -> None:
    with client_factory(redis_url=UNREACHABLE_REDIS) as client:
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {
            "database": {"status": "not_configured", "latency_ms": None},
            "redis": {"status": "unavailable", "latency_ms": None},
        },
    }


def test_readiness_unavailable_dependencies_leak_no_connection_details(
    client_factory: Callable[..., TestClient], capsys: pytest.CaptureFixture[str]
) -> None:
    with client_factory(
        database_url=UNREACHABLE_DB, redis_url=UNREACHABLE_REDIS, log_json=True
    ) as client:
        capsys.readouterr()
        response = client.get("/health/ready")
        liveness = client.get("/health")

    assert response.status_code == 503
    assert response.json()["checks"]["database"]["status"] == "unavailable"
    assert response.json()["checks"]["redis"]["status"] == "unavailable"
    logs = capsys.readouterr().out
    for secret in ("supersecretpw123", "someone", "nowhere"):
        assert secret not in response.text
        assert secret not in logs
    assert "readiness_check_failed" in logs
    # Liveness is independent of dependencies.
    assert liveness.status_code == 200


def test_session_dependency_without_database_returns_503() -> None:
    from app.main import create_app

    app: FastAPI = create_app(make_settings(redis_url=UNREACHABLE_REDIS))

    @app.get("/_test/uses-db")
    async def uses_db(session: DbSession) -> dict[str, int]:
        return {"value": (await session.execute(text("SELECT 1"))).scalar_one()}

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/uses-db")

    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == "The database is not configured."


def test_bind_tenant_rejects_non_uuid() -> None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.core.tenancy import bind_tenant, bound_tenant

    session = AsyncSession()
    with pytest.raises(TypeError):
        bind_tenant(session, "not-a-uuid")  # type: ignore[arg-type]
    org = uuid.uuid4()
    bind_tenant(session, org)
    assert bound_tenant(session) == org


def test_session_cannot_be_rebound_to_another_organisation() -> None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.core.tenancy import bind_tenant, bound_tenant

    session = AsyncSession()
    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    bind_tenant(session, org_a)

    with pytest.raises(RuntimeError, match="already bound to another organisation"):
        bind_tenant(session, org_b)
    assert bound_tenant(session) == org_a

    bind_tenant(session, org_a)  # re-binding the same organisation is harmless
    assert bound_tenant(session) == org_a
