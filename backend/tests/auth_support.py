"""Shared helpers for authentication tests."""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import Settings
from tests.conftest import make_settings

# OWASP floor: the cheapest parameters the settings allow (fast tests, still valid Argon2id).
FAST_ARGON2: dict[str, int] = {
    "argon2_memory_cost_kib": 19456,
    "argon2_time_cost": 2,
    "argon2_parallelism": 1,
}


def auth_settings(**overrides: Any) -> Settings:
    """Settings with a random per-run JWT secret (never a literal in the repository)."""
    values: dict[str, Any] = {"jwt_secret": secrets.token_hex(32), **FAST_ARGON2, **overrides}
    return make_settings(**values)


class FakeClock:
    """Deterministic wall clock for the service (tests move time instead of sleeping)."""

    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime.now(UTC).replace(microsecond=0)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


class FakeMonotonic:
    """Deterministic monotonic clock for the in-memory throttle store."""

    def __init__(self) -> None:
        self.value = 1_000.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds
