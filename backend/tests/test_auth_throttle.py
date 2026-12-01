"""Throttle logic with deterministic clocks (no Redis, no sleeping)."""

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.modules.auth.throttle import LoginThrottle, MemoryThrottleStore, normalise_client
from tests.auth_support import FakeMonotonic, auth_settings

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def clock() -> FakeMonotonic:
    return FakeMonotonic()


@pytest.fixture
def throttle(clock: FakeMonotonic) -> LoginThrottle:
    return LoginThrottle(auth_settings(), None, fallback=MemoryThrottleStore(clock=clock))


async def fail(
    throttle: LoginThrottle, times: int, ip: str = "198.51.100.1", email: str = "a@x.test"
) -> int:
    keys = throttle.keys("acme", email, ip)
    retry = 0
    for _ in range(times):
        retry = (await throttle.record_failure(keys)).retry_after_seconds
    return retry


async def test_four_failures_do_not_block(throttle: LoginThrottle) -> None:
    await fail(throttle, 4)
    assert await throttle.retry_after(throttle.keys("acme", "a@x.test", "198.51.100.1")) == 0


async def test_fifth_failure_blocks_with_exponential_backoff(throttle: LoginThrottle) -> None:
    keys = throttle.keys("acme", "a@x.test", "198.51.100.1")
    results = [(await throttle.record_failure(keys)) for _ in range(9)]
    assert [r.newly_blocked for r in results] == [False] * 4 + [True] * 5
    assert [r.retry_after_seconds for r in results[4:]] == [30, 60, 120, 240, 480]
    assert await throttle.retry_after(keys) == 480


async def test_block_is_capped_and_never_permanent(
    throttle: LoginThrottle, clock: FakeMonotonic
) -> None:
    assert await fail(throttle, 40) == 900  # capped at 15 minutes, even after many failures
    keys = throttle.keys("acme", "a@x.test", "198.51.100.1")
    clock.advance(899)
    assert await throttle.retry_after(keys) == 1
    clock.advance(1)
    assert await throttle.retry_after(keys) == 0


async def test_failure_window_expires(throttle: LoginThrottle, clock: FakeMonotonic) -> None:
    await fail(throttle, 4)
    clock.advance(900)  # window passed: the counter starts again
    await fail(throttle, 4)
    assert await throttle.retry_after(throttle.keys("acme", "a@x.test", "198.51.100.1")) == 0


async def test_success_resets_the_account_but_not_the_client(throttle: LoginThrottle) -> None:
    keys = throttle.keys("acme", "a@x.test", "198.51.100.1")
    await fail(throttle, 4)
    await throttle.record_success(keys)
    await fail(throttle, 4)
    assert await throttle.retry_after(keys) == 0  # account counter restarted at 0


async def test_account_key_ignores_case_and_whitespace(throttle: LoginThrottle) -> None:
    assert throttle.keys("ACME ", " A@X.test", None) == throttle.keys("acme", "a@x.test", None)


async def test_same_account_from_many_ips_is_blocked(throttle: LoginThrottle) -> None:
    for n in range(5):
        await fail(throttle, 1, ip=f"198.51.100.{n + 10}")
    assert await throttle.retry_after(throttle.keys("acme", "a@x.test", "203.0.113.99")) == 30


async def test_one_ip_spraying_many_accounts_is_blocked(throttle: LoginThrottle) -> None:
    for n in range(20):
        await fail(throttle, 1, email=f"user{n}@x.test")
    fresh = throttle.keys("acme", "never-tried@x.test", "198.51.100.1")
    assert await throttle.retry_after(fresh) == 30
    other_ip = throttle.keys("acme", "never-tried@x.test", "198.51.100.2")
    assert await throttle.retry_after(other_ip) == 0


async def test_ipv6_clients_are_grouped_by_slash_64(throttle: LoginThrottle) -> None:
    assert (
        throttle.keys("acme", "a@x.test", "2001:db8::1").client
        == throttle.keys("acme", "a@x.test", "2001:db8::ffff:1").client
    )
    assert (
        throttle.keys("acme", "a@x.test", "2001:db8::1").client
        != throttle.keys("acme", "a@x.test", "2001:db8:0:1::1").client
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("198.51.100.7", "198.51.100.7"),
        ("::ffff:198.51.100.7", "198.51.100.7"),
        ("2001:db8::1", "2001:db8::/64"),
        ("not-an-ip", None),
        ("", None),
        (None, None),
    ],
)
def test_client_normalisation(raw: str | None, expected: str | None) -> None:
    assert normalise_client(raw) == expected


async def test_keys_contain_no_email_or_ip(throttle: LoginThrottle) -> None:
    keys = throttle.keys("acme", "jane.doe@example.test", "198.51.100.23")
    for key in (keys.account, keys.client or ""):
        assert "jane" not in key
        assert "example" not in key
        assert "198.51" not in key
        assert key.startswith("resolveai:auth:login:")


async def test_keys_depend_on_the_server_secret() -> None:
    a = LoginThrottle(auth_settings(), None).keys("acme", "a@x.test", None)
    b = LoginThrottle(auth_settings(), None).keys("acme", "a@x.test", None)
    assert a.account != b.account  # different secrets: digests cannot be precomputed


async def test_memory_store_is_bounded(clock: FakeMonotonic) -> None:
    store = MemoryThrottleStore(max_keys=3, clock=clock)
    for n in range(10):
        await store.record_failure(f"k{n}", 60)
    assert len(store._entries) == 3


class BrokenRedis:
    """Stands in for an unreachable Redis: every operation fails."""

    def pipeline(self, transaction: bool = True) -> "BrokenRedis":
        raise RedisConnectionError("connection refused")

    async def set(self, *args: object, **kwargs: object) -> None:
        raise RedisConnectionError("connection refused")

    async def pttl(self, *args: object) -> int:
        raise RedisConnectionError("connection refused")

    async def delete(self, *args: object) -> int:
        raise RedisConnectionError("connection refused")


async def test_redis_outage_falls_back_to_memory_and_still_throttles(
    clock: FakeMonotonic, capsys: pytest.CaptureFixture[str]
) -> None:
    throttle = LoginThrottle(
        auth_settings(),
        BrokenRedis(),  # type: ignore[arg-type]
        fallback=MemoryThrottleStore(clock=clock),
    )
    keys = throttle.keys("acme", "a@x.test", "198.51.100.1")
    assert await throttle.retry_after(keys) == 0  # logins keep working
    for _ in range(5):
        await throttle.record_failure(keys)
    assert await throttle.retry_after(keys) == 30  # ...and are still throttled
