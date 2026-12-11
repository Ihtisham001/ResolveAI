"""Request context middleware: request ID, security headers, one structured log line per request.

Security headers (SEC-FU-2, SECURITY_DESIGN.md §5): every API response says it is not to be
sniffed, framed, rendered as a document, cached or read cross-origin. A response that sets one of
them itself (downloads set stricter ones) keeps its own value. The interactive docs, enabled only
in local development, keep the framework's page (it loads scripts), so they get no CSP.

Implemented as plain ASGI middleware (not Starlette's ``BaseHTTPMiddleware``), which runs the
endpoint in a separate task and therefore does not reliably propagate context variables.
"""

import re
import time
import uuid

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import get_logger

REQUEST_ID_HEADER = "X-Request-ID"
# Accept a caller-supplied ID only if it is short and safe to put in logs and headers.
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

logger = get_logger("app.request")

API_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}
# Swagger UI and ReDoc are HTML pages with scripts and styles (local development only).
_DOCS_PATHS = ("/docs", "/redoc")


def _security_headers(path: str) -> dict[str, str]:
    if path in _DOCS_PATHS or path.startswith("/docs/"):
        return {k: v for k, v in API_SECURITY_HEADERS.items() if k != "Content-Security-Policy"}
    return API_SECURITY_HEADERS


def _incoming_request_id(scope: Scope) -> str | None:
    for key, value in scope.get("headers", []):
        if key == b"x-request-id":
            candidate = value.decode("latin-1")
            return candidate if _VALID_REQUEST_ID.fullmatch(candidate) else None
    return None


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _incoming_request_id(scope) or uuid.uuid4().hex
        # Shared with outer exception handlers via request.state.request_id
        scope.setdefault("state", {})["request_id"] = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        status_code = 500
        start = time.perf_counter()
        security = _security_headers(scope["path"])

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
                for name, value in security.items():
                    headers.setdefault(name, value)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            logger.info(
                "request_completed",
                method=scope["method"],
                path=scope["path"],
                status_code=status_code,
                duration_ms=round((time.perf_counter() - start) * 1000, 2),
            )
