"""Ticket list search, date ranges, sorting and cursors (P3-T4; decisions D-P3T4-1 to D-P3T4-6).

* **Text search (``q``)** matches the ticket's subject and description (the stored English
  ``search_vector``, ``websearch_to_tsquery``), fuzzily the subject (``pg_trgm`` word similarity,
  for queries of 3+ characters), or the reference exactly. Messages and internal notes are never
  searched (D-P3T4-1). ``q`` is always a bound parameter; ``websearch_to_tsquery`` never raises on
  user syntax.
* **Date ranges** on ``created_at`` and ``updated_at``: ``from`` inclusive, ``to`` exclusive,
  timezone required, ``from < to``.
* **Sorting** from a fixed allowlist (``sort=-updated_at``). Every order ends with ``id`` as the
  tie-breaker, so a ``(value, id)`` keyset gives stable pages. ``created_at`` order is the UUIDv7
  ``id`` order (creation order).
* **Cursors.** The default order (``-created_at``) keeps the P3-T3 cursor: the last ticket's id.
  Every other order uses an opaque token (base64url JSON of sort, last value, last id) that is
  validated strictly: a token from another order, or a malformed one, is ``400 bad-request``.
  A cursor only says where a page starts inside the caller's own, already scoped results.
"""

import base64
import binascii
import json
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal, get_args

from fastapi import Query
from pydantic import AfterValidator, StringConstraints

from app.core.errors import AppError
from app.core.pagination import DEFAULT_LIMIT, MAX_LIMIT, InvalidCursorError
from app.modules.tickets.models import TICKET_PRIORITIES

MIN_FUZZY_CHARS = 3  # shorter queries match too much and make trigram index scans expensive
MAX_CURSOR_CHARS = 256

# "sla_due": the earliest SLA target not met yet, soonest first; tickets without one last (P9-T2).
StaffSort = Literal[
    "-created_at",
    "created_at",
    "-updated_at",
    "updated_at",
    "-priority",
    "priority",
    "sla_due",
    "-sla_due",
]
# Priority is internal: customers cannot sort (or infer it) by it.
CustomerSort = Literal["-created_at", "created_at", "-updated_at", "updated_at"]
DEFAULT_SORT: Final = "-created_at"
SORT_FIELDS = ("created_at", "updated_at", "priority", "sla_due")
# Tickets with no SLA target pending sort as if due at this instant (after every real one).
# Active tickets among them (no policy, or a reopened ticket whose targets are settled) sort
# just before finished ones, so "SLA due soonest" never buries open work under resolved tickets.
NO_SLA_DUE = datetime(9999, 12, 31, tzinfo=UTC)
NO_SLA_DUE_ACTIVE = datetime(9999, 12, 30, tzinfo=UTC)
FINISHED_STATUSES = ("resolved", "closed")
# Lowest to highest; "-priority" lists critical first.
PRIORITY_RANK: dict[str, int] = {priority: rank for rank, priority in enumerate(TICKET_PRIORITIES)}


def _no_control_characters(value: str) -> str:
    # NUL is not storable in PostgreSQL text and would be a 500; other control characters have
    # no place in a search either.
    if any(unicodedata.category(char) == "Cc" for char in value):
        raise ValueError("must not contain control characters")
    return value


SearchText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=200),
    AfterValidator(_no_control_characters),
]


@dataclass(frozen=True)
class SortOrder:
    field: str
    descending: bool

    @classmethod
    def parse(cls, value: str) -> "SortOrder":
        field = value.removeprefix("-")
        if field not in SORT_FIELDS:  # unreachable through the API (Literal); defensive
            raise ValueError(f"unknown sort field: {field!r}")
        return cls(field=field, descending=value.startswith("-"))

    @property
    def key(self) -> str:
        return f"{'-' if self.descending else ''}{self.field}"

    @property
    def is_default(self) -> bool:
        return self.key == DEFAULT_SORT


@dataclass(frozen=True)
class Keyset:
    """Where the next page starts: after the row with this sort value and id."""

    value: datetime | int | None  # None for created_at (the id is the value)
    id: uuid.UUID


class InvalidRangeError(AppError):
    status_code = 422
    error_type = "validation-error"
    title = "Validation error"

    def __init__(self, field: str) -> None:
        super().__init__(
            "The request contains invalid data.",
            errors=[
                {
                    "loc": ["query", f"{field}_from"],
                    "msg": f"{field}_from must be earlier than {field}_to",
                    "type": "value_error",
                }
            ],
        )


@dataclass(frozen=True)
class DateRange:
    start: datetime | None = None  # inclusive
    end: datetime | None = None  # exclusive

    @classmethod
    def checked(cls, field: str, start: datetime | None, end: datetime | None) -> "DateRange":
        if start is not None and end is not None and start >= end:
            raise InvalidRangeError(field)
        return cls(start, end)


# ------------------------------------------------------------------------------- cursors


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(token: str) -> bytes:
    if not token.isascii():
        raise ValueError("cursor is not ASCII")
    padded = token + "=" * (-len(token) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def encode_cursor(order: SortOrder, value: datetime | int | None, row_id: uuid.UUID) -> str:
    if order.is_default:
        return str(row_id)  # P3-T3 format, unchanged
    stored: Any = value.isoformat() if isinstance(value, datetime) else value
    payload = {"s": order.key, "v": stored, "id": str(row_id)}
    return _b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())


def decode_cursor(token: str, order: SortOrder) -> Keyset:
    """The keyset in ``token`` for ``order``; ``InvalidCursorError`` (400) for anything else."""
    try:
        if order.is_default:
            return Keyset(None, uuid.UUID(token))
        payload = json.loads(_b64decode(token))
        if not isinstance(payload, dict) or set(payload) != {"s", "v", "id"}:
            raise ValueError("unexpected cursor shape")
        if payload["s"] != order.key:
            raise ValueError("the cursor belongs to another sort order")
        if not isinstance(payload["id"], str):
            raise ValueError("bad id")
        row_id = uuid.UUID(payload["id"])
        return Keyset(_decode_value(order.field, payload["v"]), row_id)
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError):
        raise InvalidCursorError() from None


def _decode_value(field: str, raw: object) -> datetime | int | None:
    if field == "created_at":
        if raw is not None:
            raise ValueError("created_at cursors carry no value")
        return None
    if field in ("updated_at", "sla_due"):
        if not isinstance(raw, str):
            raise ValueError("bad timestamp")
        moment = datetime.fromisoformat(raw)
        if moment.tzinfo is None:
            raise ValueError("timestamp without timezone")
        return moment
    # priority
    if type(raw) is not int or raw not in PRIORITY_RANK.values():
        raise ValueError("bad priority rank")
    return raw


# ----------------------------------------------------------------------- request params


@dataclass(frozen=True)
class ListParams:
    """Validated search, range, order and page parameters of one list request."""

    q: str | None
    created: DateRange
    updated: DateRange
    order: SortOrder
    limit: int
    after: Keyset | None


def build_list_params(
    *,
    q: str | None,
    created_from: datetime | None,
    created_to: datetime | None,
    updated_from: datetime | None,
    updated_to: datetime | None,
    sort: str,
    limit: int,
    cursor: str | None,
) -> ListParams:
    order = SortOrder.parse(sort)
    return ListParams(
        q=q,
        created=DateRange.checked("created", created_from, created_to),
        updated=DateRange.checked("updated", updated_from, updated_to),
        order=order,
        limit=limit,
        after=decode_cursor(cursor, order) if cursor is not None else None,
    )


LimitParam = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
CursorParam = Annotated[str | None, Query(max_length=MAX_CURSOR_CHARS)]

__all__ = [
    "DEFAULT_LIMIT",
    "DEFAULT_SORT",
    "FINISHED_STATUSES",
    "MIN_FUZZY_CHARS",
    "NO_SLA_DUE",
    "NO_SLA_DUE_ACTIVE",
    "PRIORITY_RANK",
    "CursorParam",
    "CustomerSort",
    "DateRange",
    "Keyset",
    "LimitParam",
    "ListParams",
    "SearchText",
    "SortOrder",
    "StaffSort",
    "build_list_params",
    "decode_cursor",
    "encode_cursor",
]

# The sort allowlists must only name known fields (checked once, at import).
if {SortOrder.parse(v).field for v in get_args(StaffSort)} != set(SORT_FIELDS) or not {
    SortOrder.parse(v).field for v in get_args(CustomerSort)
} <= set(SORT_FIELDS) - {"priority"}:
    raise RuntimeError("ticket sort allowlists name unknown or internal fields")
