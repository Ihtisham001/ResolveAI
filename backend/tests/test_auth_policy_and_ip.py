"""Password policy, trusted-proxy client IP resolution and the auth rate limiter (no I/O)."""

from ipaddress import ip_network

import pytest

from app.core.client_ip import resolve_client_ip
from app.modules.auth.password_policy import (
    MIN_PASSWORD_LENGTH,
    common_passwords,
    password_policy_violation,
)
from app.modules.auth.rate_limit import AuthRateLimiter
from app.modules.auth.throttle import MemoryThrottleStore
from tests.auth_support import FakeMonotonic, auth_settings

# ------------------------------------------------------------------------------ password policy


def violation(password: str, email: str = "jane@example.test", slug: str = "acme") -> str | None:
    return password_policy_violation(password, email=email, org_slug=slug)


def test_a_long_uncommon_password_is_accepted() -> None:
    assert violation("violet kangaroo eats 7 lemons") is None


@pytest.mark.parametrize("password", ["", "short", "elevenchars", "ab" * 5 + "c"])
def test_minimum_length_is_twelve(password: str) -> None:
    assert violation(password) == f"Use at least {MIN_PASSWORD_LENGTH} characters."


def test_length_counts_characters_not_bytes() -> None:
    assert violation("ééééééééééé") is not None  # 11 characters, 22 bytes
    assert violation("éééééééééééé") is None  # 12 characters


def test_maximum_is_1024_bytes() -> None:
    assert violation("x" * 1025) == "Use at most 1024 bytes."


@pytest.mark.parametrize(
    "password",
    [
        "q1w2e3r4t5y6",
        "1qaz2wsx3edc",
        "Q1W2E3R4T5Y6",
        "\uff11qaz2wsx3edc",  # full-width digit one; NFKC turns it into "1"
    ],
)
def test_common_passwords_are_rejected_ignoring_case_and_width(password: str) -> None:
    assert violation(password) == "This password is too common. Choose a less predictable one."


def test_common_password_list_is_loaded_and_only_twelve_plus() -> None:
    entries = common_passwords()
    assert len(entries) == 1421
    assert all(len(entry) >= 12 for entry in entries)


@pytest.mark.parametrize(
    ("password", "email", "slug"),
    [
        ("jane.doe.longname@example.test", "Jane.Doe.Longname@example.test", "acme"),
        ("jane.doe.longname", "jane.doe.longname@example.test", "acme"),
        ("acme-industries", "x@example.test", "acme-industries"),
    ],
)
def test_email_and_organisation_are_rejected(password: str, email: str, slug: str) -> None:
    assert violation(password, email, slug) == (
        "Do not use your email address or organisation name as the password."
    )


def test_messages_never_contain_the_password() -> None:
    for password in ("short", "q1w2e3r4t5y6", "x" * 2000):
        message = violation(password) or ""
        assert password not in message


def test_no_composition_rules() -> None:
    assert violation("all lowercase words only here") is None  # NIST: length over complexity


# --------------------------------------------------------------------------------- client IP

TRUSTED = [ip_network("10.0.0.0/8"), ip_network("::1/128")]


@pytest.mark.parametrize(
    ("peer", "forwarded", "trusted", "expected"),
    [
        ("203.0.113.9", None, TRUSTED, "203.0.113.9"),
        # Untrusted peer: X-Forwarded-For is attacker-controlled and ignored.
        ("203.0.113.9", "198.51.100.1", TRUSTED, "203.0.113.9"),
        # No trusted proxies configured: header ignored.
        ("10.0.0.5", "198.51.100.1", [], "10.0.0.5"),
        # Trusted proxy: the client is the rightmost untrusted hop.
        ("10.0.0.5", "198.51.100.1", TRUSTED, "198.51.100.1"),
        # A forged leftmost entry cannot win over what the proxy appended.
        ("10.0.0.5", "1.2.3.4, 198.51.100.1", TRUSTED, "198.51.100.1"),
        ("10.0.0.5", "198.51.100.1, 10.0.0.7", TRUSTED, "198.51.100.1"),
        ("10.0.0.5", "garbage", TRUSTED, None),
        ("10.0.0.5", "10.0.0.6", TRUSTED, "10.0.0.5"),
        ("::1", "2001:db8::7", TRUSTED, "2001:db8::7"),
        ("testclient", None, TRUSTED, None),
        (None, "198.51.100.1", TRUSTED, None),
    ],
)
def test_client_ip_resolution(
    peer: str | None, forwarded: str | None, trusted: list[object], expected: str | None
) -> None:
    assert resolve_client_ip(peer, forwarded, trusted) == expected  # type: ignore[arg-type]


def test_trusted_proxies_setting_is_validated() -> None:
    assert auth_settings(trusted_proxies="10.0.0.0/8, 192.168.1.1").trusted_proxy_networks == [
        ip_network("10.0.0.0/8"),
        ip_network("192.168.1.1/32"),
    ]
    with pytest.raises(ValueError, match="TRUSTED_PROXIES"):
        auth_settings(trusted_proxies="not-a-network")


@pytest.mark.parametrize(
    ("environment", "explicit", "expected"),
    [
        ("local", None, False),
        ("test", None, True),
        ("production", None, True),
        ("local", True, True),
    ],
)
def test_cookie_secure_defaults(environment: str, explicit: bool | None, expected: bool) -> None:
    extra = (
        {"database_url": "postgresql+psycopg://u:p@h/d", "public_app_url": "https://app.test"}
        if environment == "production"
        else {}
    )
    settings = auth_settings(environment=environment, refresh_cookie_secure=explicit, **extra)
    assert settings.cookie_secure is expected


def test_production_refuses_an_insecure_cookie() -> None:
    with pytest.raises(ValueError, match="Secure in production"):
        auth_settings(
            environment="production",
            database_url="postgresql+psycopg://u:p@h/d",
            public_app_url="https://app.test",
            refresh_cookie_secure=False,
        )


# ------------------------------------------------------------------------------ rate limiting


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_rate_limit_is_per_ip_per_minute() -> None:
    wall = [600.0]  # start of a minute
    store = MemoryThrottleStore(clock=FakeMonotonic())
    limiter = AuthRateLimiter(
        auth_settings(auth_rate_limit_per_minute=3), None, fallback=store, clock=lambda: wall[0]
    )
    assert [await limiter.hit("198.51.100.1") for _ in range(3)] == [0, 0, 0]
    wall[0] = 620.0
    assert await limiter.hit("198.51.100.1") == 40  # 4th request: wait until the minute ends
    assert await limiter.hit("198.51.100.2") == 0  # other clients are unaffected
    wall[0] = 660.0  # next window
    assert await limiter.hit("198.51.100.1") == 0


@pytest.mark.anyio
async def test_requests_without_an_ip_share_one_bucket() -> None:
    limiter = AuthRateLimiter(
        auth_settings(auth_rate_limit_per_minute=2),
        None,
        fallback=MemoryThrottleStore(clock=FakeMonotonic()),
        clock=lambda: 600.0,
    )
    assert [await limiter.hit(None) for _ in range(3)] == [0, 0, 60]
