"""Consistent error responses using RFC 9457 Problem Details (``application/problem+json``).

Every error body has the shape::

    {"type": "...", "title": "...", "status": 404, "detail": "...",
     "request_id": "...", "errors": [...]}

Unexpected exceptions are logged with a stack trace but return a generic 500 with no
internal details.

Database errors are logged in a sanitised, structured form. PostgreSQL error messages can quote
data values, e.g. ``DETAIL: Key (email)=(jane@example.com) already exists`` or
``invalid input syntax for type uuid: "..."``, so their text is never logged. Instead the log
records the SQLSTATE code, constraint/table/column names, the SQL statement (placeholders only;
the engine uses ``hide_parameters=True``) and the stack frames.
"""

import traceback
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import StatementError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.middleware import REQUEST_ID_HEADER

PROBLEM_CONTENT_TYPE = "application/problem+json"
logger = get_logger("app.errors")


class AppError(Exception):
    """Base class for expected, domain-level errors raised by services."""

    status_code: int = 400
    error_type: str = "bad-request"
    title: str = "Bad request"

    def __init__(
        self,
        detail: str | None = None,
        *,
        headers: dict[str, str] | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(detail or self.title)
        self.detail = detail or self.title
        # Extra response headers (e.g. Retry-After, WWW-Authenticate) and field errors.
        self.headers = headers
        self.errors = errors


class NotFoundError(AppError):
    status_code = 404
    error_type = "not-found"
    title = "Resource not found"


class ConflictError(AppError):
    status_code = 409
    error_type = "conflict"
    title = "Conflict"


def _problem_type_base(request: Request) -> str:
    # Use the app's own settings (tests and create_app() may override them).
    override = request.app.dependency_overrides.get(get_settings, get_settings)
    return str(override().problem_type_base_url)


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def problem_response(
    request: Request,
    *,
    status: int,
    error_type: str,
    title: str,
    detail: str | None = None,
    errors: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    request_id = _request_id(request)
    body: dict[str, Any] = {
        "type": f"{_problem_type_base(request)}{error_type}",
        "title": title,
        "status": status,
        "detail": detail or title,
        "request_id": request_id,
    }
    if errors:
        body["errors"] = errors
    response_headers = dict(headers or {})
    if request_id:
        response_headers[REQUEST_ID_HEADER] = request_id
    return JSONResponse(
        body, status_code=status, headers=response_headers, media_type=PROBLEM_CONTENT_TYPE
    )


async def _app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)  # noqa: S101 - narrowing for the type checker
    return problem_response(
        request,
        status=exc.status_code,
        error_type=exc.error_type,
        title=exc.title,
        detail=exc.detail,
        errors=exc.errors,
        headers=exc.headers,
    )


async def _http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101
    try:
        title = HTTPStatus(exc.status_code).phrase
    except ValueError:
        title = "Error"
    detail = exc.detail if isinstance(exc.detail, str) else title
    return problem_response(
        request,
        status=exc.status_code,
        error_type=title.lower().replace(" ", "-"),
        title=title,
        detail=detail,
        headers=dict(exc.headers) if exc.headers else None,
    )


async def _validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101
    # Only location, message and type are returned. The rejected input value is not echoed back.
    errors = [
        {"loc": list(err.get("loc", ())), "msg": err.get("msg", ""), "type": err.get("type", "")}
        for err in exc.errors()
    ]
    return problem_response(
        request,
        status=422,
        error_type="validation-error",
        title="Validation error",
        detail="The request contains invalid data.",
        errors=errors,
    )


def _find_database_error(exc: BaseException) -> StatementError | None:
    """Return the first SQLAlchemy statement error in the exception chain, if any."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, StatementError):
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None


def database_error_details(error: StatementError) -> dict[str, Any]:
    """Diagnostic fields that identify a database error without any data values."""
    original = getattr(error, "orig", None)
    diagnostics = getattr(original, "diag", None)
    return {
        "db_error": type(original).__name__ if original is not None else type(error).__name__,
        "sqlstate": getattr(original, "sqlstate", None),
        "constraint": getattr(diagnostics, "constraint_name", None),
        "table": getattr(diagnostics, "table_name", None),
        "column": getattr(diagnostics, "column_name", None),
        "sql": error.statement,
    }


async def _unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    database_error = _find_database_error(exc)
    if database_error is None:
        logger.exception("unhandled_exception", exc_type=type(exc).__name__)
    else:
        # No exception message and no exc_info: both would include the server's message text.
        logger.error(
            "unhandled_exception",
            exc_type=type(exc).__name__,
            **database_error_details(database_error),
            stack="".join(traceback.format_tb(exc.__traceback__)),
        )
    return problem_response(
        request,
        status=500,
        error_type="internal-error",
        title="Internal server error",
        detail="An unexpected error occurred. Quote the request ID when reporting it.",
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    app.add_exception_handler(Exception, _unhandled_error_handler)
