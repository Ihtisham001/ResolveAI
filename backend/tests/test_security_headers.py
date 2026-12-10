"""API security headers (SEC-FU-2, SECURITY_DESIGN.md §5)."""

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.middleware import API_SECURITY_HEADERS
from app.main import create_app


def _assert_all(headers: object) -> None:
    for name, value in API_SECURITY_HEADERS.items():
        assert headers[name] == value, name  # type: ignore[index]


def test_every_api_response_carries_the_security_headers(client: TestClient) -> None:
    _assert_all(client.get("/health").headers)
    # Errors from the framework and from the app's handlers alike.
    _assert_all(client.get("/api/v1/no-such-route").headers)
    _assert_all(client.get("/api/v1/auth/me").headers)


def test_a_response_keeps_a_header_it_sets_itself(settings: Settings) -> None:
    app: FastAPI = create_app(settings)

    @app.get("/own-headers")
    def own() -> JSONResponse:
        return JSONResponse({}, headers={"Cache-Control": "private, max-age=60"})

    with TestClient(app) as client:
        response = client.get("/own-headers")
    assert response.headers["Cache-Control"] == "private, max-age=60"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers.get_list("Cache-Control") == ["private, max-age=60"]


def test_local_docs_pages_get_no_csp_but_the_other_headers(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"docs_enabled": True}))
    with TestClient(app) as client:
        docs = client.get("/docs")
        schema = client.get("/openapi.json")
    assert docs.status_code == 200
    assert "Content-Security-Policy" not in docs.headers
    assert docs.headers["X-Frame-Options"] == "DENY"
    assert schema.headers["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"
