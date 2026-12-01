import uuid

import pytest

from app.core.ids import uuid7


def test_uuid7_version_and_variant() -> None:
    value = uuid7()
    assert value.version == 7
    assert value.variant == uuid.RFC_4122


def test_uuid7_encodes_the_timestamp() -> None:
    ms = 1_764_633_600_000  # 2025-12-02T00:00:00Z
    assert uuid7(ms).int >> 80 == ms


def test_uuid7_sorts_by_creation_time() -> None:
    earlier, later = uuid7(1_000), uuid7(1_001)
    assert earlier < later
    assert str(earlier) < str(later)  # also as text (index order on the uuid type)


def test_uuid7_is_random_within_the_same_millisecond() -> None:
    values = {uuid7(42) for _ in range(5_000)}
    assert len(values) == 5_000


@pytest.mark.parametrize("ms", [-1, 1 << 48])
def test_uuid7_rejects_out_of_range_timestamps(ms: int) -> None:
    with pytest.raises(ValueError, match="out of range"):
        uuid7(ms)
