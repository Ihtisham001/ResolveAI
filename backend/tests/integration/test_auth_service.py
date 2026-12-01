"""P2-T2 authentication core against the real database (RLS) and Redis.

Time is controlled with a fake clock (session expiry, family cap) and Redis TTLs are asserted
directly, so nothing here sleeps.
"""

import asyncio
import hashlib
import secrets
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import argon2
import psycopg
import pytest
from redis.asyncio import Redis

from app.core.config import Settings
from app.core.database import Database
from app.modules.auth.errors import (
    InvalidCredentialsError,
    InvalidSessionError,
    LoginThrottledError,
)
from app.modules.auth.passwords import PasswordHasher
from app.modules.auth.service import AuthService, AuthTokens
from app.modules.auth.throttle import MemoryThrottleStore
from app.modules.auth.tokens import AccessTokenService
from tests.auth_support import FakeClock, auth_settings
from tests.integration.conftest import StackUrls, libpq_dsn
from tests.integration.identity import Org, as_app, create_org, scalar

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PASSWORD = "a long and unique passphrase 4 tests"


# ----------------------------------------------------------------------------- fixtures


@pytest.fixture
def settings() -> Settings:
    return auth_settings()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
async def redis(urls: StackUrls) -> AsyncIterator[Redis]:
    client: Redis = Redis.from_url(urls.redis)
    yield client
    await client.aclose()


@pytest.fixture
async def service(
    urls: StackUrls, settings: Settings, redis: Redis, clock: FakeClock
) -> AsyncIterator[AuthService]:
    database = Database(urls.app_db)
    yield AuthService(database, settings, redis=redis, clock=clock)
    await database.dispose()


@pytest.fixture
def org(urls: StackUrls, migrated: None, settings: Settings) -> Org:
    """An organisation whose admin has a real Argon2id hash of PASSWORD."""
    created = create_org(urls, "auth")
    with as_app(urls, created.id) as conn:
        conn.execute(
            "UPDATE users SET password_hash = %s WHERE id = %s",
            (PasswordHasher(settings).hash(PASSWORD), created.admin_id),
        )
    return created


@pytest.fixture
def ip() -> str:
    """A fresh client address per test, so IP counters never interfere across tests."""
    return f"10.{secrets.randbelow(255)}.{secrets.randbelow(255)}.{secrets.randbelow(254) + 1}"


def admin_email(org: Org) -> str:
    return f"admin@{org.slug}.test"


async def login(service: AuthService, org: Org, ip: str, **overrides: Any) -> AuthTokens:
    values: dict[str, Any] = {
        "org_slug": org.slug,
        "email": admin_email(org),
        "password": PASSWORD,
        "client_ip": ip,
        **overrides,
    }
    return await service.authenticate(**values)


def audit_actions(urls: StackUrls, org_id: uuid.UUID | None) -> list[tuple[str, dict[str, Any]]]:
    """Audit rows for an organisation, or the pre-auth (NULL) rows.

    NULL-organisation rows are unreadable by design, so this reads them as the owner with
    RLS lifted inside a transaction that is rolled back.
    """
    with psycopg.connect(libpq_dsn(urls.owner_db)) as conn:
        conn.execute("ALTER TABLE audit_logs NO FORCE ROW LEVEL SECURITY")
        rows = conn.execute(
            "SELECT action, metadata FROM audit_logs WHERE organization_id IS NOT DISTINCT FROM %s "
            "ORDER BY created_at, id",
            (org_id,),
        ).fetchall()
        conn.rollback()
    return [(action, metadata) for action, metadata in rows]


def session_rows(urls: StackUrls, org: Org) -> list[dict[str, Any]]:
    with as_app(urls, org.id) as conn:
        cursor = conn.execute(
            "SELECT * FROM auth_sessions WHERE user_id = %s ORDER BY created_at, id",
            (org.admin_id,),
        )
        names = [column.name for column in cursor.description or []]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


# ---------------------------------------------------------------------------------- login


async def test_successful_login_issues_tokens_and_stores_only_a_hash(
    urls: StackUrls, service: AuthService, settings: Settings, org: Org, ip: str, clock: FakeClock
) -> None:
    tokens = await login(service, org, ip, user_agent="pytest/1.0")

    claims = AccessTokenService(settings).verify(tokens.access_token)
    assert (claims.user_id, claims.organization_id) == (org.admin_id, org.id)
    assert (claims.role, claims.permissions_version, claims.session_id) == (
        "admin",
        1,
        tokens.session_id,
    )

    rows = [row for row in session_rows(urls, org) if row["id"] == tokens.session_id]
    assert len(rows) == 1
    row = rows[0]
    assert row["refresh_token_hash"] == hashlib.sha256(tokens.refresh_token.encode()).digest()
    assert tokens.refresh_token not in repr(row)
    assert row["organization_id"] == org.id
    assert row["expires_at"] == clock.now + timedelta(days=7) == tokens.refresh_expires_at
    assert (row["user_agent"], str(row["ip"])) == ("pytest/1.0", ip)

    with as_app(urls, org.id) as conn:
        user = conn.execute(
            "SELECT failed_login_count, last_login_at FROM users WHERE id = %s", (org.admin_id,)
        ).fetchone()
    assert user == (0, clock.now)
    assert ("login_success", {"rehashed": False}) in audit_actions(urls, org.id)


@pytest.mark.parametrize(
    ("overrides", "reason", "org_known"),
    [
        ({"password": "wrong password entirely"}, "wrong_password", True),
        ({"email": "nobody@example.test"}, "unknown_user", True),
        ({"org_slug": "no-such-organisation"}, "unknown_organization", False),
        ({"org_slug": "Not A Valid Slug!"}, "unknown_organization", False),
    ],
)
async def test_every_failure_is_the_same_generic_error(
    urls: StackUrls,
    service: AuthService,
    org: Org,
    ip: str,
    overrides: dict[str, str],
    reason: str,
    org_known: bool,
) -> None:
    with pytest.raises(InvalidCredentialsError) as raised:
        await login(service, org, ip, **overrides)
    assert raised.value.detail == "The organisation, email or password is incorrect."
    assert raised.value.status_code == 401

    actions = audit_actions(urls, org.id if org_known else None)
    assert ("login_failed", {"reason": reason}) in actions


async def test_disabled_user_with_correct_password_gets_the_same_error(
    urls: StackUrls, service: AuthService, org: Org, ip: str
) -> None:
    with as_app(urls, org.id) as conn:
        conn.execute("UPDATE users SET status = 'disabled' WHERE id = %s", (org.admin_id,))
    with pytest.raises(InvalidCredentialsError):
        await login(service, org, ip)
    assert ("login_failed", {"reason": "disabled_user"}) in audit_actions(urls, org.id)
    assert session_rows(urls, org) == [
        row for row in session_rows(urls, org) if row["id"] == org.session_id
    ]


async def test_wrong_password_counts_failures_on_the_user(
    urls: StackUrls, service: AuthService, org: Org, ip: str
) -> None:
    for _ in range(2):
        with pytest.raises(InvalidCredentialsError):
            await login(service, org, ip, password="nope")
    with as_app(urls, org.id) as conn:
        assert (
            scalar(conn, "SELECT failed_login_count FROM users WHERE id = %s", (org.admin_id,)) == 2
        )
    await login(service, org, ip)
    with as_app(urls, org.id) as conn:
        assert (
            scalar(conn, "SELECT failed_login_count FROM users WHERE id = %s", (org.admin_id,)) == 0
        )


async def test_login_upgrades_an_outdated_hash(
    urls: StackUrls, redis: Redis, clock: FakeClock, org: Org, ip: str
) -> None:
    stronger = auth_settings(argon2_memory_cost_kib=24576, argon2_time_cost=3)
    database = Database(urls.app_db)
    try:
        await AuthService(database, stronger, redis=redis, clock=clock).authenticate(
            org.slug, admin_email(org), PASSWORD, client_ip=ip
        )
    finally:
        await database.dispose()
    with as_app(urls, org.id) as conn:
        stored = scalar(conn, "SELECT password_hash FROM users WHERE id = %s", (org.admin_id,))
    assert isinstance(stored, str)
    params = argon2.extract_parameters(stored)
    assert (params.memory_cost, params.time_cost) == (24576, 3)
    assert ("login_success", {"rehashed": True}) in audit_actions(urls, org.id)


async def test_permissions_version_comes_from_the_user_row(
    urls: StackUrls, service: AuthService, settings: Settings, org: Org, ip: str
) -> None:
    with as_app(urls, org.id) as conn:
        conn.execute("UPDATE users SET permissions_version = 5 WHERE id = %s", (org.admin_id,))
    tokens = await login(service, org, ip)
    assert AccessTokenService(settings).verify(tokens.access_token).permissions_version == 5


# ----------------------------------------------------------------------------- throttling


async def test_five_failures_block_even_the_correct_password(
    urls: StackUrls, service: AuthService, redis: Redis, org: Org, ip: str
) -> None:
    for _ in range(5):
        with pytest.raises(InvalidCredentialsError):
            await login(service, org, ip, password="guess")
    with pytest.raises(LoginThrottledError) as raised:
        await login(service, org, ip)  # the right password, but blocked
    assert 1 <= raised.value.retry_after_seconds <= 30
    assert raised.value.status_code == 429

    throttled = [a for a in audit_actions(urls, org.id) if a[0] == "login_throttled"]
    assert throttled == [("login_throttled", {"retry_after_seconds": 30})]  # once, not per attempt

    keys = service._throttle.keys(org.slug, admin_email(org), ip)
    assert 0 < await redis.pttl(f"{keys.account}:blocked") <= 30_000
    assert 0 < await redis.ttl(f"{keys.account}:failures") <= 900  # bounded window


async def test_unknown_accounts_are_throttled_identically(
    service: AuthService, org: Org, ip: str
) -> None:
    """No enumeration: a made-up email locks and reports exactly like a real one."""
    outcomes = []
    for email in (admin_email(org), "made.up.person@example.test"):
        for _ in range(5):
            with pytest.raises(InvalidCredentialsError):
                await login(service, org, ip, email=email, password="guess")
        with pytest.raises(LoginThrottledError) as raised:
            await login(service, org, ip, email=email, password="guess")
        outcomes.append((type(raised.value), raised.value.detail, raised.value.retry_after_seconds))
        ip = f"10.250.{secrets.randbelow(255)}.{secrets.randbelow(254) + 1}"
    assert outcomes[0] == outcomes[1]


async def test_one_client_spraying_many_accounts_is_blocked(
    service: AuthService, org: Org, ip: str
) -> None:
    for n in range(20):
        with pytest.raises(InvalidCredentialsError):
            await login(service, org, ip, email=f"spray{n}@example.test", password="guess")
    with pytest.raises(LoginThrottledError):
        await login(service, org, ip)  # a different, real account from the same client


async def test_success_clears_the_account_counter(
    service: AuthService, redis: Redis, org: Org, ip: str
) -> None:
    for _ in range(4):
        with pytest.raises(InvalidCredentialsError):
            await login(service, org, ip, password="guess")
    await login(service, org, ip)
    keys = service._throttle.keys(org.slug, admin_email(org), ip)
    assert await redis.exists(f"{keys.account}:failures") == 0
    assert keys.client is not None
    assert int(await redis.get(f"{keys.client}:failures") or 0) == 4  # the client counter stays


async def test_redis_outage_keeps_logins_working_and_throttled(
    urls: StackUrls, settings: Settings, clock: FakeClock, org: Org, ip: str
) -> None:
    unreachable: Redis = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    database = Database(urls.app_db)
    service = AuthService(database, settings, redis=unreachable, clock=clock)
    try:
        await login(service, org, ip)  # works without Redis
        for _ in range(5):
            with pytest.raises(InvalidCredentialsError):
                await login(service, org, ip, password="guess")
        with pytest.raises(LoginThrottledError):
            await login(service, org, ip)  # in-memory fallback still throttles
        assert isinstance(service._throttle._fallback, MemoryThrottleStore)
    finally:
        await database.dispose()
        await unreachable.aclose()


# ---------------------------------------------------------------------------- refresh tokens


async def test_refresh_rotates_the_token_within_the_same_family(
    urls: StackUrls, service: AuthService, settings: Settings, org: Org, ip: str, clock: FakeClock
) -> None:
    clock.advance(minutes=-30)  # stays in the past, so the access tokens verify against real time
    first = await login(service, org, ip)
    clock.advance(minutes=20)
    second = await service.refresh(first.refresh_token)

    assert second.refresh_token != first.refresh_token
    assert second.session_id != first.session_id
    assert AccessTokenService(settings).verify(second.access_token).session_id == second.session_id
    assert second.organization_id == org.id

    rows = {row["id"]: row for row in session_rows(urls, org)}
    old, new = rows[first.session_id], rows[second.session_id]
    assert old["revoked_at"] == clock.now
    assert new["revoked_at"] is None
    assert new["family_id"] == old["family_id"]
    assert new["expires_at"] == clock.now + timedelta(days=7)  # sliding


async def test_rotated_token_cannot_be_used_again_and_reuse_revokes_the_family(
    urls: StackUrls, service: AuthService, org: Org, ip: str, clock: FakeClock
) -> None:
    first = await login(service, org, ip)
    clock.advance(minutes=1)
    second = await service.refresh(first.refresh_token)
    clock.advance(minutes=1)

    with pytest.raises(InvalidSessionError):
        await service.refresh(first.refresh_token)  # replay of the rotated token
    with pytest.raises(InvalidSessionError):
        await service.refresh(second.refresh_token)  # the whole family is now revoked

    actions = audit_actions(urls, org.id)
    reuse = [metadata for action, metadata in actions if action == "refresh_token_reuse_detected"]
    assert len(reuse) == 1
    assert reuse[0]["sessions_revoked"] == 1
    family = {row["family_id"] for row in session_rows(urls, org) if row["id"] == second.session_id}
    assert all(
        row["revoked_at"] is not None
        for row in session_rows(urls, org)
        if row["family_id"] in family
    )


async def test_concurrent_refreshes_rotate_exactly_once(
    urls: StackUrls, service: AuthService, org: Org, ip: str, clock: FakeClock
) -> None:
    tokens = await login(service, org, ip)
    clock.advance(minutes=1)
    results = await asyncio.gather(
        service.refresh(tokens.refresh_token),
        service.refresh(tokens.refresh_token),
        return_exceptions=True,
    )
    successes = [r for r in results if isinstance(r, AuthTokens)]
    failures = [r for r in results if isinstance(r, InvalidSessionError)]
    assert (len(successes), len(failures)) == (1, 1)
    # Strict reuse detection (SECURITY_DESIGN.md §2): the losing request looks like a replay, so
    # the family is revoked. Clients must make refreshes single-flight.
    with pytest.raises(InvalidSessionError):
        await service.refresh(successes[0].refresh_token)


async def test_logged_out_token_is_rejected_without_reuse_alarm(
    urls: StackUrls, service: AuthService, org: Org, ip: str
) -> None:
    tokens = await login(service, org, ip)
    await service.logout(tokens.refresh_token, client_ip=ip)
    await service.logout(tokens.refresh_token, client_ip=ip)  # idempotent
    with pytest.raises(InvalidSessionError):
        await service.refresh(tokens.refresh_token)
    actions = [action for action, _ in audit_actions(urls, org.id)]
    assert actions.count("logout") == 1
    assert "refresh_token_reuse_detected" not in actions


@pytest.mark.parametrize("token", ["", "garbage", "x" * 43, secrets.token_urlsafe(32)])
async def test_unknown_or_malformed_refresh_tokens_are_rejected(
    service: AuthService, token: str
) -> None:
    with pytest.raises(InvalidSessionError):
        await service.refresh(token)
    await service.logout(token)  # silently ignored


async def test_expired_session_is_rejected(
    service: AuthService, org: Org, ip: str, clock: FakeClock
) -> None:
    tokens = await login(service, org, ip)
    clock.advance(days=7)
    with pytest.raises(InvalidSessionError):
        await service.refresh(tokens.refresh_token)


async def test_session_family_cannot_outlive_thirty_days(
    service: AuthService, org: Org, ip: str, clock: FakeClock
) -> None:
    login_time = clock.now
    tokens = await login(service, org, ip)
    for _ in range(4):  # an active user refreshing every 6 days
        clock.advance(days=6)
        tokens = await service.refresh(tokens.refresh_token)
    assert clock.now - login_time == timedelta(days=24)
    clock.advance(days=5)  # day 29: allowed, but expiry is capped at day 30
    tokens = await service.refresh(tokens.refresh_token)
    assert tokens.refresh_expires_at == login_time + timedelta(days=30)
    clock.advance(days=1)  # day 30
    with pytest.raises(InvalidSessionError):
        await service.refresh(tokens.refresh_token)


async def test_disabled_user_cannot_refresh(
    urls: StackUrls, service: AuthService, org: Org, ip: str
) -> None:
    tokens = await login(service, org, ip)
    with as_app(urls, org.id) as conn:
        conn.execute("UPDATE users SET status = 'disabled' WHERE id = %s", (org.admin_id,))
    with pytest.raises(InvalidSessionError):
        await service.refresh(tokens.refresh_token)
    row = next(row for row in session_rows(urls, org) if row["id"] == tokens.session_id)
    assert row["revoked_at"] is not None


async def test_revoke_all_sessions_of_a_user(
    urls: StackUrls, service: AuthService, org: Org, ip: str
) -> None:
    first, second = await login(service, org, ip), await login(service, org, ip)
    # org's fixture session plus the two logins
    assert await service.revoke_all_sessions(org.id, org.admin_id, reason="deactivated") == 3
    for tokens in (first, second):
        with pytest.raises(InvalidSessionError):
            await service.refresh(tokens.refresh_token)
    assert ("sessions_revoked", {"count": 3, "reason": "deactivated"}) in audit_actions(
        urls, org.id
    )


async def test_revocation_is_scoped_to_the_bound_organisation(
    urls: StackUrls, service: AuthService, org: Org, ip: str
) -> None:
    other = create_org(urls, "other")
    tokens = await login(service, org, ip)
    # Wrong organisation for this user: RLS makes the user's sessions invisible -> nothing revoked.
    assert await service.revoke_all_sessions(other.id, org.admin_id, reason="test") == 0
    assert (await service.refresh(tokens.refresh_token)).organization_id == org.id


# -------------------------------------------------------------------- secrets stay secret


async def test_no_secret_reaches_logs_audit_or_session_rows(
    urls: StackUrls,
    service: AuthService,
    org: Org,
    ip: str,
    clock: FakeClock,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("DEBUG")
    tokens = await login(service, org, ip)
    clock.advance(minutes=1)
    rotated = await service.refresh(tokens.refresh_token)
    with pytest.raises(InvalidCredentialsError):
        await login(service, org, ip, password="wrong-secret-attempt")
    with pytest.raises(InvalidSessionError):
        await service.refresh(tokens.refresh_token)
    await service.logout(rotated.refresh_token)

    secrets_seen = [
        PASSWORD,
        "wrong-secret-attempt",
        tokens.refresh_token,
        rotated.refresh_token,
        tokens.access_token,
        hashlib.sha256(tokens.refresh_token.encode()).hexdigest(),
    ]
    output = capsys.readouterr()
    logged = output.out + output.err + caplog.text
    audit = repr(audit_actions(urls, org.id))
    sessions = repr(session_rows(urls, org))
    for secret in secrets_seen:
        assert secret not in logged
        assert secret not in audit
        assert secret not in sessions
    assert admin_email(org) not in logged
