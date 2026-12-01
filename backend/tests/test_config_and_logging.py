import json
import secrets
from collections.abc import Callable
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings


def test_settings_read_prefixed_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESOLVEAI_ENVIRONMENT", "production")
    monkeypatch.setenv("RESOLVEAI_LOG_LEVEL", "WARNING")
    monkeypatch.setenv("RESOLVEAI_DATABASE_URL", "postgresql+psycopg://u:p@db:5432/resolveai")
    monkeypatch.setenv("RESOLVEAI_JWT_SECRET", secrets.token_hex(32))  # required in production
    monkeypatch.setenv("RESOLVEAI_PUBLIC_APP_URL", "https://app.test")  # https in production

    settings = Settings(_env_file=None)

    assert settings.environment is Environment.PRODUCTION
    assert settings.log_level == "WARNING"
    assert settings.is_production


def test_invalid_environment_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESOLVEAI_ENVIRONMENT", "staging-typo")

    with pytest.raises(ValueError, match="environment"):
        Settings(_env_file=None)


def test_api_docs_available_outside_production(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(environment=Environment.LOCAL)

    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_api_docs_disabled_in_production(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(
        environment=Environment.PRODUCTION,
        database_url="postgresql+psycopg://u:p@127.0.0.1:1/unused",  # required in production
        jwt_secret=secrets.token_hex(32),  # required in production
        public_app_url="https://app.test",  # https in production
    )

    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/health").status_code == 200


def test_json_request_log_contains_request_id_and_no_body(
    client_factory: Callable[..., TestClient], capsys: pytest.CaptureFixture[str]
) -> None:
    client = client_factory(log_json=True)
    capsys.readouterr()  # discard startup output

    response = client.get("/health?email=someone@example.com", headers={"X-Request-ID": "log-1"})

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    request_logs = [line for line in lines if line.get("event") == "request_completed"]
    assert len(request_logs) == 1
    log = request_logs[0]
    assert log["request_id"] == "log-1" == response.headers["X-Request-ID"]
    assert log["method"] == "GET"
    assert log["path"] == "/health"
    assert log["status_code"] == 200
    assert log["level"] == "info"
    assert isinstance(log["duration_ms"], float)
    # The query string (which may hold personal data) is not logged.
    assert "someone@example.com" not in json.dumps(lines)


def test_unhandled_exception_is_logged_with_request_id(
    client_factory: Callable[..., TestClient], capsys: pytest.CaptureFixture[str]
) -> None:
    client = client_factory(log_json=True)
    app = cast(FastAPI, client.app)

    @app.get("/_test/boom")
    async def boom() -> None:
        raise RuntimeError("boom")

    capsys.readouterr()
    client.get("/_test/boom", headers={"X-Request-ID": "boom-1"})

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    errors = [line for line in lines if line.get("event") == "unhandled_exception"]
    assert len(errors) == 1
    assert errors[0]["request_id"] == "boom-1"
    assert errors[0]["level"] == "error"
    assert "RuntimeError" in errors[0]["exception"]
