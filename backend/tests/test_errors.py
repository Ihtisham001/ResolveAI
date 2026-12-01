"""Error responses follow RFC 9457 and never leak internals."""

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from app.core.errors import ConflictError, NotFoundError

PROBLEM = "application/problem+json"
INTERNAL_DETAIL = "connection to internal-db-host-7 refused"


class Payload(BaseModel):
    name: str = Field(min_length=3)
    count: int


@pytest.fixture
def error_client(app: FastAPI) -> Iterator[TestClient]:
    """Attach test-only routes that raise each kind of error."""

    @app.get("/_test/not-found")
    async def raise_not_found() -> None:
        raise NotFoundError("Ticket ACME-000001 was not found.")

    @app.get("/_test/conflict")
    async def raise_conflict() -> None:
        raise ConflictError()

    @app.get("/_test/crash")
    async def crash() -> None:
        raise RuntimeError(INTERNAL_DETAIL)

    @app.post("/_test/validate")
    async def validate(payload: Payload) -> Payload:
        return payload

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def assert_problem(response_json: dict[str, object], status: int, request_id: str) -> None:
    assert response_json["status"] == status
    assert response_json["request_id"] == request_id
    assert str(response_json["type"]).startswith(
        "https://github.com/Ihtisham001/ResolveAI/blob/main/docs/API_DESIGN.md#"
    )
    assert response_json["title"]
    assert response_json["detail"]


def test_unknown_route_returns_problem_404(error_client: TestClient) -> None:
    response = error_client.get("/does-not-exist")

    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM
    assert_problem(response.json(), 404, response.headers["X-Request-ID"])


def test_wrong_method_returns_problem_405(error_client: TestClient) -> None:
    response = error_client.post("/health")

    assert response.status_code == 405
    assert response.headers["content-type"] == PROBLEM
    assert "allow" in response.headers


def test_domain_error_maps_to_status_and_detail(error_client: TestClient) -> None:
    response = error_client.get("/_test/not-found")

    assert response.status_code == 404
    body = response.json()
    assert body["detail"] == "Ticket ACME-000001 was not found."
    assert body["type"].endswith("API_DESIGN.md#not-found")


def test_domain_error_default_detail(error_client: TestClient) -> None:
    response = error_client.get("/_test/conflict")

    assert response.status_code == 409
    assert response.json()["detail"] == "Conflict"


def test_validation_error_lists_fields_without_echoing_input(error_client: TestClient) -> None:
    response = error_client.post("/_test/validate", json={"name": "ab", "count": "not-a-number"})

    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM
    body = response.json()
    assert_problem(body, 422, response.headers["X-Request-ID"])
    locations = {tuple(err["loc"]) for err in body["errors"]}
    assert locations == {("body", "name"), ("body", "count")}
    assert all(set(err) == {"loc", "msg", "type"} for err in body["errors"])
    assert "not-a-number" not in response.text


def test_unhandled_exception_returns_generic_500(error_client: TestClient) -> None:
    response = error_client.get("/_test/crash", headers={"X-Request-ID": "crash-test-1"})

    assert response.status_code == 500
    assert response.headers["content-type"] == PROBLEM
    assert response.headers["X-Request-ID"] == "crash-test-1"
    assert_problem(response.json(), 500, "crash-test-1")
    assert INTERNAL_DETAIL not in response.text
    assert "RuntimeError" not in response.text
    assert "Traceback" not in response.text


def test_database_error_details_without_values() -> None:
    from sqlalchemy.exc import IntegrityError

    from app.core.errors import database_error_details

    class FakeDiag:
        constraint_name = "uq_users_email"
        table_name = "users"
        column_name = None

    class FakeUniqueViolationError(Exception):
        sqlstate = "23505"
        diag = FakeDiag()

    error = IntegrityError(
        "INSERT INTO users (email) VALUES (%(email)s)",
        {"email": "secret@example.com"},
        FakeUniqueViolationError("DETAIL: Key (email)=(secret@example.com) already exists."),
    )

    details = database_error_details(error)

    assert details == {
        "db_error": "FakeUniqueViolationError",
        "sqlstate": "23505",
        "constraint": "uq_users_email",
        "table": "users",
        "column": None,
        "sql": "INSERT INTO users (email) VALUES (%(email)s)",
    }
    assert "secret@example.com" not in str(details)


def test_find_database_error_handles_chains_and_cycles() -> None:
    from sqlalchemy.exc import OperationalError

    from app.core.errors import _find_database_error

    db_error = OperationalError("SELECT 1", {}, Exception("down"))
    outer = RuntimeError("wrapper")
    outer.__cause__ = db_error
    assert _find_database_error(outer) is db_error

    first, second = ValueError("a"), ValueError("b")
    first.__context__, second.__context__ = second, first  # cycle, no database error
    assert _find_database_error(first) is None
