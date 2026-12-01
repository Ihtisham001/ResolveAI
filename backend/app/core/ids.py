"""Primary-key generation: UUIDv7 (docs/DATABASE_DESIGN.md §1).

UUIDv7 (RFC 9562 §5.7) starts with a 48-bit Unix timestamp in milliseconds, so new keys sort
roughly by creation time and B-tree inserts stay at the right edge of the index. The remaining
74 bits are random (``secrets``), so IDs are not guessable or enumerable.

Python 3.12 has no ``uuid.uuid7`` (added in 3.14), and this is small enough not to justify a
dependency.
"""

import secrets
import time
import uuid

_MAX_TIMESTAMP_MS = (1 << 48) - 1


def uuid7(timestamp_ms: int | None = None) -> uuid.UUID:
    """Return a new random UUIDv7. ``timestamp_ms`` is for tests only."""
    ms = time.time_ns() // 1_000_000 if timestamp_ms is None else timestamp_ms
    if not 0 <= ms <= _MAX_TIMESTAMP_MS:
        raise ValueError("timestamp out of range for UUIDv7")
    value = (
        (ms << 80)  # unix_ts_ms: 48 bits
        | (0x7 << 76)  # version: 4 bits
        | (secrets.randbits(12) << 64)  # rand_a: 12 bits
        | (0b10 << 62)  # variant (RFC 9562): 2 bits
        | secrets.randbits(62)  # rand_b: 62 bits
    )
    return uuid.UUID(int=value)


__all__ = ["uuid7"]
