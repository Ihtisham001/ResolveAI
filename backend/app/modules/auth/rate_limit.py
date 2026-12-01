"""Per-client-IP limit for the public auth endpoints (SECURITY_DESIGN.md §5: 10/min/IP).

Fixed one-minute windows in Redis (``INCR`` on a per-minute key with a TTL), with the same
in-memory fallback as the login throttle when Redis is unavailable (SYSTEM_ARCHITECTURE.md).
This is independent of the login throttle: it limits *all* auth requests from one client, while
the throttle limits *failed* logins per account and per IP.

Requests without a usable client IP share one bucket, so they are limited together.
"""

import hashlib
import hmac
import time
from collections.abc import Callable

from redis.asyncio import Redis

from app.core.config import Settings
from app.modules.auth.throttle import LoginThrottle, MemoryThrottleStore, normalise_client

KEY_PREFIX = "resolveai:auth:rate"
_LABEL = b"resolveai auth rate limit v1"


class AuthRateLimiter:
    def __init__(
        self,
        settings: Settings,
        redis: Redis | None,
        *,
        fallback: MemoryThrottleStore | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        # Reuses the throttle's store selection (Redis first, in-memory fallback).
        self._stores = LoginThrottle(settings, redis, fallback=fallback)
        secret = settings.jwt_secret
        assert secret is not None  # noqa: S101  (LoginThrottle already enforces it)
        self._key = hmac.new(secret.get_secret_value().encode(), _LABEL, "sha256").digest()
        self._limit = settings.auth_rate_limit_per_minute
        self._clock = clock

    async def hit(self, ip: str | None) -> int:
        """Count one request; return 0 if allowed, else seconds until the window resets."""
        now = self._clock()
        window = int(now // 60)
        client = normalise_client(ip) or "unknown"
        digest = hmac.new(self._key, client.encode(), hashlib.sha256).hexdigest()
        count = await self._stores.count(f"{KEY_PREFIX}:{digest}:{window}", 60)
        if count > self._limit:
            return max(int((window + 1) * 60 - now), 1)
        return 0
