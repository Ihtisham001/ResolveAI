"""P3-T4 ticket search rules without a database: ``q`` validation, date ranges, sort allowlists
and cursor encoding/validation (app/modules/tickets/search.py)."""

import base64
import json
import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, get_args

import pytest
from pydantic import TypeAdapter, ValidationError

from app.core.ids import uuid7
from app.core.pagination import InvalidCursorError
from app.modules.tickets.search import (
    DEFAULT_SORT,
    NO_SLA_DUE,
    PRIORITY_RANK,
    CustomerSort,
    DateRange,
    InvalidRangeError,
    SearchText,
    SortOrder,
    StaffSort,
    build_list_params,
    decode_cursor,
    encode_cursor,
)

SEARCH = TypeAdapter(SearchText)
NOW = datetime(2026, 12, 3, 12, 30, 15, 123456, tzinfo=UTC)


def token(payload: Any) -> str:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


# ------------------------------------------------------------------------------------ q


@pytest.mark.parametrize(
    ("raw", "stored"),
    [("refund", "refund"), ("  card declined  ", "card declined"), ("ab", "ab"),
     ("x" * 200, "x" * 200), ("Zahlung fehlgeschlagen ü", "Zahlung fehlgeschlagen ü"),
     ('"exact phrase" -spam or', '"exact phrase" -spam or')],
)  # fmt: skip
def test_search_text_is_stripped_and_kept(raw: str, stored: str) -> None:
    assert SEARCH.validate_python(raw) == stored


@pytest.mark.parametrize(
    "raw", ["", " ", "a", "  a  ", "x" * 201, "nul\x00byte", "bell\x07", "tab\there", "line\nbreak"]
)
def test_search_text_rejects_short_long_and_control_characters(raw: str) -> None:
    with pytest.raises(ValidationError):
        SEARCH.validate_python(raw)


# ---------------------------------------------------------------------------- dates


def test_date_ranges_need_from_before_to() -> None:
    later = NOW + timedelta(seconds=1)
    assert DateRange.checked("created", NOW, later) == DateRange(NOW, later)
    assert DateRange.checked("created", NOW, None) == DateRange(NOW, None)
    assert DateRange.checked("created", None, NOW) == DateRange(None, NOW)
    for start, end in ((NOW, NOW), (later, NOW)):
        with pytest.raises(InvalidRangeError) as raised:
            DateRange.checked("updated", start, end)
        assert raised.value.status_code == 422
        errors = raised.value.errors
        assert errors is not None and errors[0]["loc"] == ["query", "updated_from"]


def test_build_list_params_checks_both_ranges() -> None:
    common: dict[str, Any] = {"q": None, "sort": DEFAULT_SORT, "limit": 10, "cursor": None}
    with pytest.raises(InvalidRangeError):
        build_list_params(created_from=NOW, created_to=NOW, updated_from=None, updated_to=None,
                          **common)  # fmt: skip
    with pytest.raises(InvalidRangeError):
        build_list_params(created_from=None, created_to=None, updated_from=NOW,
                          updated_to=NOW - timedelta(days=1), **common)  # fmt: skip


# ---------------------------------------------------------------------------- sorting


def test_sort_allowlists() -> None:
    assert set(get_args(StaffSort)) == {
        "-created_at", "created_at", "-updated_at", "updated_at", "-priority", "priority",
        "sla_due", "-sla_due",
    }  # fmt: skip
    # Priority and SLA due times are internal: never a customer sort.
    assert set(get_args(CustomerSort)) == {"-created_at", "created_at", "-updated_at", "updated_at"}
    assert DEFAULT_SORT == "-created_at"
    assert SortOrder.parse("-updated_at") == SortOrder("updated_at", descending=True)
    assert SortOrder.parse("priority") == SortOrder("priority", descending=False)
    assert SortOrder.parse(DEFAULT_SORT).is_default
    for bad in ("id", "-subject", "--priority", "updated_at;drop", ""):
        with pytest.raises(ValueError, match="unknown sort field"):
            SortOrder.parse(bad)


def test_priority_rank_puts_critical_highest() -> None:
    assert PRIORITY_RANK == {"low": 0, "medium": 1, "high": 2, "critical": 3}


# ---------------------------------------------------------------------------- cursors


def test_the_default_cursor_is_still_the_last_id() -> None:
    """Backward compatibility: P3-T3 cursors (a bare ticket id) keep working."""
    order = SortOrder.parse(DEFAULT_SORT)
    row_id = uuid7()
    assert encode_cursor(order, None, row_id) == str(row_id)
    assert decode_cursor(str(row_id), order).id == row_id
    assert decode_cursor(str(row_id), order).value is None
    for bad in ("not-a-uuid", "", token({"s": "-created_at", "v": None, "id": str(row_id)})):
        with pytest.raises(InvalidCursorError):
            decode_cursor(bad, order)


@pytest.mark.parametrize(
    ("sort", "value"),
    [("created_at", None), ("-updated_at", NOW), ("updated_at", NOW.astimezone(timezone(
        timedelta(hours=5, minutes=30)))), ("-priority", 3), ("priority", 0),
     ("sla_due", NOW), ("-sla_due", NO_SLA_DUE)],
)  # fmt: skip
def test_other_cursors_round_trip(sort: str, value: Any) -> None:
    order = SortOrder.parse(sort)
    row_id = uuid7()
    encoded = encode_cursor(order, value, row_id)
    assert encoded.isascii() and "=" not in encoded and len(encoded) <= 256
    keyset = decode_cursor(encoded, order)
    assert (keyset.value, keyset.id) == (value, row_id)


def test_a_cursor_from_another_sort_is_rejected() -> None:
    row_id = uuid7()
    cursors = {
        sort: encode_cursor(SortOrder.parse(sort), value, row_id)
        for sort, value in (("-created_at", None), ("created_at", None), ("-updated_at", NOW),
                            ("updated_at", NOW), ("-priority", 2), ("priority", 2))
    }  # fmt: skip
    for made_for, cursor in cursors.items():
        for used_with in cursors:
            if used_with == made_for:
                continue
            with pytest.raises(InvalidCursorError):
                decode_cursor(cursor, SortOrder.parse(used_with))


@pytest.mark.parametrize(
    "cursor",
    [
        "", "!!!", "é", "a", "abc", token(b"\xff\xfe"), token(b"not json"), token([1, 2]),
        token("string"), token(None), token({}),
        token({"s": "-updated_at", "v": NOW.isoformat()}),
        token({"s": "-updated_at", "v": NOW.isoformat(), "id": str(uuid.uuid4()), "x": 1}),
        token({"s": "-updated_at", "v": NOW.isoformat(), "id": "not-a-uuid"}),
        token({"s": "-updated_at", "v": NOW.isoformat(), "id": 12}),
        token({"s": "-updated_at", "v": NOW.isoformat(), "id": None}),
        token({"s": "-updated_at", "v": "2026-12-03T12:00:00", "id": str(uuid.uuid4())}),
        token({"s": "-updated_at", "v": "yesterday", "id": str(uuid.uuid4())}),
        token({"s": "-updated_at", "v": 1700000000, "id": str(uuid.uuid4())}),
        token({"s": "-updated_at", "v": None, "id": str(uuid.uuid4())}),
        token({"s": "-updated_at", "v": "' OR 1=1 --", "id": str(uuid.uuid4())}),
        token({"s": "updated_at", "v": NOW.isoformat(), "id": str(uuid.uuid4())}),
        token({"s": ["-updated_at"], "v": NOW.isoformat(), "id": str(uuid.uuid4())}),
    ],
)  # fmt: skip
def test_malformed_updated_at_cursors_are_400(cursor: str) -> None:
    with pytest.raises(InvalidCursorError) as raised:
        decode_cursor(cursor, SortOrder.parse("-updated_at"))
    assert raised.value.status_code == 400


@pytest.mark.parametrize("value", [-1, 4, 1.0, 2.5, True, "3", None, [3], {"rank": 3}])
def test_priority_cursors_need_a_known_integer_rank(value: Any) -> None:
    cursor = token({"s": "-priority", "v": value, "id": str(uuid7())})
    with pytest.raises(InvalidCursorError):
        decode_cursor(cursor, SortOrder.parse("-priority"))


@pytest.mark.parametrize("value", [NOW.isoformat(), 0, ""])
def test_created_at_cursors_carry_no_value(value: Any) -> None:
    cursor = token({"s": "created_at", "v": value, "id": str(uuid7())})
    with pytest.raises(InvalidCursorError):
        decode_cursor(cursor, SortOrder.parse("created_at"))


def test_build_list_params_decodes_the_cursor_for_the_requested_sort() -> None:
    row_id = uuid7()
    common: dict[str, Any] = {"q": "refund", "created_from": None, "created_to": None,
                              "updated_from": None, "updated_to": None, "limit": 5}  # fmt: skip
    cursor = encode_cursor(SortOrder.parse("-priority"), 1, row_id)
    params = build_list_params(sort="-priority", cursor=cursor, **common)
    assert params.after is not None and (params.after.value, params.after.id) == (1, row_id)
    assert params.q == "refund" and params.limit == 5
    with pytest.raises(InvalidCursorError):
        build_list_params(sort="priority", cursor=cursor, **common)
