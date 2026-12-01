"""Login throttling (SECURITY_DESIGN.md §2 "Lockout"; SYSTEM_ARCHITECTURE.md "Rate limiting").

Two independent counters per login attempt:

* **account**: org slug + email (normalised). Keyed on what the client *typed*, not on whether the
  account exists, so unknown accounts are throttled exactly like real ones (no enumeration).
* **client**: the client IP; IPv6 addresses are grouped by /64, because one host usually controls
  a whole /64.

Each failure increments both counters within a sliding window (default 15 min). Once a counter
reaches its limit (account 5, IP 20), every further failure blocks that key for
``base * 2^(failures - limit)`` seconds, capped (30 s ... 15 min). Blocks always expire: there is
no permanent lockout an attacker could use to lock real users out. A successful login clears the
account counter (not the IP counter).

Keys never contain an email or IP: they are HMAC-SHA256 digests keyed with a server secret, so a
Redis dump does not reveal who tried to log in.

**Redis outage policy:** if Redis fails, the throttle switches to a bounded in-memory store in this
process (and logs a warning without identifiers). Throttling therefore degrades to per-process
limits instead of disappearing, and logins keep working. Each call retries Redis first, so the
shared store is used again as soon as it recovers.
"""

import hashlib
import hmac
import ipaddress
import math
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger("app.auth.throttle")
KEY_PREFIX = "resolveai:auth:login"
_KEY_DERIVATION_LABEL = b"resolveai login throttle v1"


class ThrottleStore(Protocol):
    async def record_failure(self, key: str, window_seconds: int) -> int: ...
    async def block(self, key: str, seconds: int) -> None: ...
    async def blocked_for(self, key: str) -> float: ...
    async def clear(self, key: str) -> None: ...


class RedisThrottleStore:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def record_failure(self, key: str, window_seconds: int) -> int:
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(f"{key}:failures")
            pipe.expire(f"{key}:failures", window_seconds)  # sliding window
            count, _ = await pipe.execute()
        return int(count)

    async def block(self, key: str, seconds: int) -> None:
        await self._redis.set(f"{key}:blocked", b"1", ex=seconds)

    async def blocked_for(self, key: str) -> float:
        ttl_ms = int(await self._redis.pttl(f"{key}:blocked"))  # -2 missing, -1 no expiry
        return max(ttl_ms, 0) / 1000

    async def clear(self, key: str) -> None:
        await self._redis.delete(f"{key}:failures", f"{key}:blocked")


class MemoryThrottleStore:
    """Per-process fallback with the same semantics. Bounded: the oldest keys are evicted."""

    def __init__(self, max_keys: int = 10_000, clock: Callable[[], float] = time.monotonic) -> None:
        self._max_keys = max_keys
        self._clock = clock
        self._entries: OrderedDict[str, tuple[int, float]] = OrderedDict()  # key -> (value, expiry)

    def _get(self, key: str) -> int | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        value, expires = entry
        if expires <= self._clock():
            del self._entries[key]
            return None
        return value

    def _set(self, key: str, value: int, ttl: float) -> None:
        self._entries[key] = (value, self._clock() + ttl)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_keys:
            self._entries.popitem(last=False)

    async def record_failure(self, key: str, window_seconds: int) -> int:
        count = (self._get(f"{key}:failures") or 0) + 1
        self._set(f"{key}:failures", count, window_seconds)
        return count

    async def block(self, key: str, seconds: int) -> None:
        self._set(f"{key}:blocked", 1, seconds)

    async def blocked_for(self, key: str) -> float:
        if self._get(f"{key}:blocked") is None:
            return 0.0
        return max(self._entries[f"{key}:blocked"][1] - self._clock(), 0.0)

    async def clear(self, key: str) -> None:
        for suffix in (":failures", ":blocked"):
            self._entries.pop(f"{key}{suffix}", None)


@dataclass(frozen=True)
class ThrottleKeys:
    account: str
    client: str | None


@dataclass(frozen=True)
class FailureOutcome:
    # True when this failure created (or extended) a block: worth one audit entry.
    newly_blocked: bool
    retry_after_seconds: int


def normalise_client(ip: str | None) -> str | None:
    if not ip:
        return None
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.IPv6Network(f"{address}/64", strict=False))
    return str(address)


class LoginThrottle:
    def __init__(
        self,
        settings: Settings,
        redis: Redis | None,
        *,
        fallback: MemoryThrottleStore | None = None,
    ) -> None:
        secret = settings.jwt_secret
        if secret is None:
            raise RuntimeError("RESOLVEAI_JWT_SECRET is required for login throttling keys")
        # Derived key: the throttle never uses the JWT signing key directly.
        self._key = hmac.new(
            secret.get_secret_value().encode(), _KEY_DERIVATION_LABEL, "sha256"
        ).digest()
        self._settings = settings
        self._primary = RedisThrottleStore(redis) if redis is not None else None
        self._fallback = fallback or MemoryThrottleStore()
        self._using_fallback = False

    def keys(self, org_slug: str, email: str, client_ip: str | None) -> ThrottleKeys:
        account = f"{org_slug.strip().lower()}\x00{email.strip().lower()}"
        client = normalise_client(client_ip)
        return ThrottleKeys(
            account=f"{KEY_PREFIX}:account:{self._digest(account)}",
            client=f"{KEY_PREFIX}:client:{self._digest(client)}" if client else None,
        )

    def _digest(self, value: str) -> str:
        return hmac.new(self._key, value.encode(), hashlib.sha256).hexdigest()

    async def _call[T](self, action: Callable[[ThrottleStore], Awaitable[T]]) -> T:
        if self._primary is not None:
            try:
                result = await action(self._primary)
            except (RedisError, OSError):
                if not self._using_fallback:
                    logger.warning("login_throttle_fallback", store="memory", reason="redis_error")
                self._using_fallback = True
            else:
                if self._using_fallback:
                    logger.info("login_throttle_recovered", store="redis")
                self._using_fallback = False
                return result
        return await action(self._fallback)

    async def retry_after(self, keys: ThrottleKeys) -> int:
        """Seconds until a login attempt for these keys is allowed again (0 = allowed now)."""
        waits = [await self._call(lambda store: store.blocked_for(keys.account))]
        if keys.client:
            client = keys.client
            waits.append(await self._call(lambda store: store.blocked_for(client)))
        return math.ceil(max(waits))

    async def record_failure(self, keys: ThrottleKeys) -> FailureOutcome:
        window = self._settings.login_failure_window_seconds
        limits = [(keys.account, self._settings.login_account_max_failures)]
        if keys.client:
            limits.append((keys.client, self._settings.login_ip_max_failures))
        newly_blocked, longest = False, 0
        for key, limit in limits:
            count = await self.count(key, window)
            if count >= limit:
                seconds = self.block_seconds(count - limit)
                await self._block(key, seconds)
                newly_blocked, longest = True, max(longest, seconds)
        return FailureOutcome(newly_blocked=newly_blocked, retry_after_seconds=longest)

    async def count(self, key: str, window: int) -> int:
        """Increment a counter that expires ``window`` seconds after its last increment."""

        async def action(store: ThrottleStore) -> int:
            return await store.record_failure(key, window)

        return await self._call(action)

    async def _block(self, key: str, seconds: int) -> None:
        async def action(store: ThrottleStore) -> None:
            await store.block(key, seconds)

        await self._call(action)

    async def record_success(self, keys: ThrottleKeys) -> None:
        await self._call(lambda store: store.clear(keys.account))

    def block_seconds(self, extra_failures: int) -> int:
        base = self._settings.login_block_base_seconds
        cap = self._settings.login_block_max_seconds
        # Cap the exponent first so huge counters cannot create huge integers.
        return int(min(base * 2 ** min(extra_failures, 32), cap))
