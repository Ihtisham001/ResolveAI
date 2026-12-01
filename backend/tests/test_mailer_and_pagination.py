"""P2-T5 building blocks without the stack: mailer, cursor pagination and the new settings."""

import socket
import uuid

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.core.errors import register_exception_handlers
from app.core.mailer import DisabledMailer, OutgoingEmail, SmtpMailer, create_mailer
from app.core.pagination import MAX_LIMIT, PageParams, page_params
from tests.conftest import make_settings

MESSAGE = OutgoingEmail(to="person@example.test", subject="Hello", text="secret-link-123")


def closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])  # released on exit: nothing listens there


# ------------------------------------------------------------------------------------ mailer


def test_mailer_is_disabled_without_an_smtp_host() -> None:
    mailer = create_mailer(make_settings())
    assert isinstance(mailer, DisabledMailer)
    assert mailer.enabled is False


@pytest.mark.anyio
async def test_disabled_mailer_sends_nothing() -> None:
    assert await DisabledMailer().send(MESSAGE) is False


def test_mailer_uses_smtp_when_configured() -> None:
    mailer = create_mailer(make_settings(smtp_host="127.0.0.1"))
    assert isinstance(mailer, SmtpMailer)
    assert mailer.enabled is True


@pytest.mark.anyio
async def test_unreachable_smtp_returns_false_and_logs_nothing_sensitive(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mailer = SmtpMailer(
        make_settings(smtp_host="127.0.0.1", smtp_port=closed_port(), smtp_timeout_seconds=2)
    )
    assert await mailer.send(MESSAGE) is False
    logged = caplog.text
    assert "email_send_failed" in logged
    assert MESSAGE.to not in logged
    assert MESSAGE.text not in logged


def test_header_injection_is_refused_before_sending() -> None:
    mailer = SmtpMailer(make_settings(smtp_host="127.0.0.1", smtp_port=closed_port()))
    injected = OutgoingEmail(to="a@example.test", subject="Hi\r\nBcc: x@evil.test", text="t")
    with pytest.raises(ValueError, match=r"linefeed|carriage return"):
        mailer._build(injected)  # send() turns this into False without connecting


# -------------------------------------------------------------------------------- pagination


def pagination_client() -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/items")
    async def items(params: PageParams = Depends(page_params)) -> dict[str, str | int | None]:  # noqa: B008
        return {"limit": params.limit, "after": str(params.after) if params.after else None}

    return TestClient(app, raise_server_exceptions=False)


def test_pagination_defaults_and_cursor() -> None:
    client = pagination_client()
    assert client.get("/items").json() == {"limit": 25, "after": None}
    cursor = str(uuid.uuid4())
    assert client.get("/items", params={"cursor": cursor, "limit": 5}).json() == {
        "limit": 5,
        "after": cursor,
    }


def test_pagination_rejects_bad_input() -> None:
    client = pagination_client()
    assert client.get("/items", params={"cursor": "not-a-cursor"}).status_code == 400
    assert client.get("/items", params={"limit": 0}).status_code == 422
    assert client.get("/items", params={"limit": MAX_LIMIT + 1}).status_code == 422


# ---------------------------------------------------------------------------------- settings


def test_public_app_url_must_be_http_or_https() -> None:
    with pytest.raises(ValueError, match="PUBLIC_APP_URL"):
        make_settings(public_app_url="javascript:alert(1)")


def test_public_app_url_must_be_https_in_production() -> None:
    with pytest.raises(ValueError, match="https in production"):
        make_settings(
            environment="production",
            database_url="postgresql+psycopg://u:p@h/d",
            jwt_secret="x" * 64,
            public_app_url="http://app.example.test",
        )


def test_app_base_url_has_no_trailing_slash() -> None:
    assert make_settings(public_app_url="https://app.test/").app_base_url == "https://app.test"
