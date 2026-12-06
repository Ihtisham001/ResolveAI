"""Duplicate settings parsing (P6-T3): stored values outside the range fall back to the default."""

import pytest

from app.modules.similarity import settings as dup
from app.modules.similarity.views import _snippet


@pytest.mark.parametrize(
    ("stored", "expected"),
    [({}, 0.95), ({"duplicate_threshold": 0.8}, 0.8), ({"duplicate_threshold": 0.5}, 0.95),
     ({"duplicate_threshold": True}, 0.95), ({"duplicate_threshold": "0.9"}, 0.95)],
)  # fmt: skip
def test_duplicate_threshold(stored: dict[str, object], expected: float) -> None:
    assert dup.duplicate_threshold(stored) == expected


def test_suggestions_are_on_unless_switched_off() -> None:
    assert dup.suggestions_enabled({}) is True
    assert dup.suggestions_enabled({"duplicate_suggestions_enabled": "no"}) is True
    assert dup.suggestions_enabled({"duplicate_suggestions_enabled": False}) is False


def test_reply_snippet_is_flattened_and_capped() -> None:
    assert _snippet(None) is None
    assert _snippet("Hi,\n\n  we refunded it.") == "Hi, we refunded it."
    long = _snippet("word " * 100)
    assert long is not None and len(long) == 240 and long.endswith("…")
