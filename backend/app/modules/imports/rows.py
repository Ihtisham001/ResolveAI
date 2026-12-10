"""Cleaning and validating one CSV row (P11-T2; FR-10.3, FR-10.4). Pure: no I/O.

Cleaning: Unicode NFC and trimmed values; empty means missing; the subject's whitespace runs
become single spaces; line breaks in the description become ``\\n``; status and priority
synonyms map to ResolveAI's values; dates without an offset are in the organisation's timezone.

Rules (each failure is reported with its field, so one dry run lists every problem of a row):

* subject 1-200 characters, description 1-10,000, external ids and the customer name at most
  200, emails a plausible address of at most 254 characters;
* created_at between 2000-01-01 and now (plus five minutes of clock skew); first response,
  resolution and closing not before creation, and closing not before resolution;
* status ``resolved`` needs ``resolved_at``; ``closed`` needs ``closed_at`` (its resolution time
  defaults to the closing time); an unresolved status must not carry those times;
* category and assignee must exist in the organisation.

``content_hash`` (DATABASE_DESIGN.md §3.2, D-P11T3-1) is the sha256 of the customer, the creation
time and the case-folded, whitespace-collapsed subject and description: the same ticket exported
twice hashes the same, while a customer's recurring identical question at another time does not.
"""

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from app.modules.imports.csvfile import clean_text
from app.modules.tickets import state_machine as sm
from app.modules.tickets.models import MAX_BODY_CHARS

MAX_SUBJECT_CHARS: Final = 200
MAX_REF_CHARS: Final = 200
MAX_NAME_CHARS: Final = 200
MAX_EMAIL_CHARS: Final = 254
EARLIEST: Final = datetime(2000, 1, 1, tzinfo=UTC)
CLOCK_SKEW: Final = timedelta(minutes=5)
_EMAIL: Final = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SPACES: Final = re.compile(r"\s+")

STATUS_SYNONYMS: Final = {
    "open": sm.OPEN, "new": sm.OPEN, "opened": sm.OPEN, "active": sm.OPEN, "unassigned": sm.OPEN,
    "in_progress": sm.IN_PROGRESS, "in progress": sm.IN_PROGRESS, "working": sm.IN_PROGRESS,
    "assigned": sm.IN_PROGRESS, "in-progress": sm.IN_PROGRESS, "processing": sm.IN_PROGRESS,
    "pending": sm.PENDING, "waiting": sm.PENDING, "on hold": sm.PENDING, "on-hold": sm.PENDING,
    "on_hold": sm.PENDING, "hold": sm.PENDING, "awaiting customer": sm.PENDING,
    "waiting on customer": sm.PENDING,
    "resolved": sm.RESOLVED, "solved": sm.RESOLVED, "done": sm.RESOLVED, "fixed": sm.RESOLVED,
    "closed": sm.CLOSED, "complete": sm.CLOSED, "completed": sm.CLOSED,
    "escalated": sm.ESCALATED,
}  # fmt: skip
PRIORITY_SYNONYMS: Final = {
    "low": "low", "minor": "low", "p4": "low", "trivial": "low",
    "medium": "medium", "normal": "medium", "moderate": "medium", "p3": "medium",
    "high": "high", "major": "high", "p2": "high", "important": "high",
    "critical": "critical", "urgent": "critical", "blocker": "critical", "p1": "critical",
    "emergency": "critical",
}  # fmt: skip
UNRESOLVED: Final = frozenset({sm.OPEN, sm.IN_PROGRESS, sm.PENDING, sm.ESCALATED})
_SLASH_FORMATS: Final = ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y")


@dataclass(frozen=True)
class RowContext:
    """What validation needs from the organisation, loaded once per run."""

    timezone: ZoneInfo
    now: datetime
    day_first: bool
    categories: dict[str, uuid.UUID]  # case-folded key and name -> id
    staff: dict[str, uuid.UUID]  # case-folded email -> user id


@dataclass(frozen=True)
class Issue:
    field: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"field": self.field, "message": self.message}


@dataclass(frozen=True)
class CleanRow:
    row_number: int
    external_ref: str | None
    subject: str
    description: str
    customer_email: str | None
    customer_name: str | None
    customer_ref: str | None
    status: str
    priority: str
    category_id: uuid.UUID | None
    assignee_id: uuid.UUID | None
    created_at: datetime
    first_response_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    content_hash: bytes


def raw_values(headers: list[str], values: list[str]) -> dict[str, str]:
    """The row as ``{column: value}`` for the error report (extra values get numbered keys)."""
    raw = {header: values[i] if i < len(values) else "" for i, header in enumerate(headers)}
    for extra, value in enumerate(values[len(headers) :], start=len(headers) + 1):
        raw[f"(column {extra})"] = value
    return raw


def parse_datetime(value: str, context: RowContext) -> datetime:
    """ISO 8601 (``T`` or space, optional seconds and offset, or a date alone) or day/month/year
    with slashes (month/day/year when the import's ``day_first`` option is off)."""
    parsed: datetime | None = None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        if "/" in value:
            for pattern in _SLASH_FORMATS:
                fmt = pattern if context.day_first else pattern.replace("%d/%m", "%m/%d")
                try:
                    parsed = datetime.strptime(value, fmt)
                    break
                except ValueError:
                    continue
    if parsed is None:
        raise ValueError(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=context.timezone)
    return parsed.astimezone(UTC)


def _hash(customer: str, created_at: datetime, subject: str, description: str) -> bytes:
    def fold(text: str) -> str:
        return _SPACES.sub(" ", text).strip().casefold()

    parts = (customer.casefold(), created_at.isoformat(), fold(subject), fold(description))
    return hashlib.sha256("\x1f".join(parts).encode()).digest()


class _Row:
    """One row's values by field, collecting issues as fields are read."""

    def __init__(self, values: dict[str, str]) -> None:
        self.values = values
        self.issues: list[Issue] = []

    def text(self, key: str, max_chars: int) -> str | None:
        value = self.values.get(key, "")
        if not value:
            return None
        if len(value) > max_chars:
            self.issues.append(Issue(key, f"is longer than {max_chars:,} characters"))
            return None
        return value

    def required(self, key: str, max_chars: int) -> str | None:
        value = self.text(key, max_chars)
        if value is None and not self.values.get(key):
            self.issues.append(Issue(key, "is required"))
        return value

    def email(self, key: str) -> str | None:
        value = self.text(key, MAX_EMAIL_CHARS)
        if value is not None and not _EMAIL.fullmatch(value):
            self.issues.append(Issue(key, f'"{value}" is not a valid email address'))
            return None
        return value.lower() if value is not None else None

    def when(self, key: str, context: RowContext) -> datetime | None:
        value = self.values.get(key, "")
        if not value:
            return None
        try:
            parsed = parse_datetime(value, context)
        except ValueError:
            self.issues.append(Issue(key, f'"{value}" is not a date and time we understand'))
            return None
        if parsed < EARLIEST or parsed > context.now + CLOCK_SKEW:
            self.issues.append(Issue(key, f'"{value}" is before 2000 or in the future'))
            return None
        return parsed

    def lookup(self, key: str, table: dict[str, uuid.UUID], what: str) -> uuid.UUID | None:
        value = self.values.get(key, "")
        if not value:
            return None
        found = table.get(value.casefold())
        if found is None:
            self.issues.append(Issue(key, f'"{value}" is not {what}'))
        return found

    def synonym(self, key: str, table: dict[str, str], default: str | None) -> str | None:
        value = self.values.get(key, "")
        if not value:
            return default
        found = table.get(_SPACES.sub(" ", value.casefold()))
        if found is None:
            self.issues.append(Issue(key, f'"{value}" is not a known {key}'))
        return found


def clean_row(
    row_number: int,
    values: list[str],
    headers: list[str],
    mapping: dict[str, str],
    context: RowContext,
) -> CleanRow | list[Issue]:
    if len(values) > len(headers) and any(v.strip() for v in values[len(headers) :]):
        return [Issue("row", f"has {len(values)} values but the header has {len(headers)}")]
    position = {header: i for i, header in enumerate(headers)}
    by_field = {
        key: clean_text(values[position[header]]) if position[header] < len(values) else ""
        for key, header in mapping.items()
    }
    row = _Row(by_field)
    subject = row.required("subject", MAX_SUBJECT_CHARS)
    if subject is not None:
        subject = _SPACES.sub(" ", subject)
    description = row.required("description", MAX_BODY_CHARS)
    if description is not None:
        description = description.replace("\r\n", "\n").replace("\r", "\n")
    external_ref = row.text("external_id", MAX_REF_CHARS)
    customer_email = row.email("customer_email")
    customer_ref = row.text("customer_external_id", MAX_REF_CHARS)
    customer_name = row.text("customer_name", MAX_NAME_CHARS)
    if (
        customer_email is None
        and customer_ref is None
        and not any(by_field.get(key) for key in ("customer_email", "customer_external_id"))
    ):
        row.issues.append(Issue("customer_email", "a customer email or customer ID is required"))
    priority = row.synonym("priority", PRIORITY_SYNONYMS, "medium")
    status = row.synonym("status", STATUS_SYNONYMS, None)
    category_id = row.lookup("category", context.categories, "one of your categories")
    assignee_id = row.lookup("assignee_email", context.staff, "an agent or admin of yours")
    created_at = row.when("created_at", context)
    if created_at is None and not by_field.get("created_at"):
        row.issues.append(Issue("created_at", "is required"))
    first_response_at = row.when("first_response_at", context)
    resolved_at = row.when("resolved_at", context)
    closed_at = row.when("closed_at", context)

    if status is None and not by_field.get("status"):
        status = sm.CLOSED if closed_at else sm.RESOLVED if resolved_at else sm.OPEN
    if status == sm.CLOSED and closed_at is None and not by_field.get("closed_at"):
        row.issues.append(Issue("closed_at", "is required when the status is closed"))
    if status == sm.RESOLVED and resolved_at is None and not by_field.get("resolved_at"):
        row.issues.append(Issue("resolved_at", "is required when the status is resolved"))
    if status in UNRESOLVED and (resolved_at or closed_at):
        row.issues.append(Issue("status", f"is {status} but a resolved or closed time is given"))
    if status == sm.RESOLVED and closed_at is not None:
        row.issues.append(Issue("closed_at", "is given but the status is resolved, not closed"))
    if status == sm.CLOSED and resolved_at is None:
        resolved_at = closed_at
    if created_at is not None:
        for key, moment in (
            ("first_response_at", first_response_at),
            ("resolved_at", resolved_at),
            ("closed_at", closed_at),
        ):
            if moment is not None and moment < created_at:
                row.issues.append(Issue(key, "is before created_at"))
    if resolved_at is not None and closed_at is not None and closed_at < resolved_at:
        row.issues.append(Issue("closed_at", "is before resolved_at"))

    if row.issues:
        return row.issues
    if not (subject and description and created_at and status and priority):  # unreachable
        return [Issue("row", "could not be read")]
    customer_key = f"ref:{customer_ref}" if customer_ref else f"email:{customer_email}"
    return CleanRow(
        row_number=row_number,
        external_ref=external_ref,
        subject=subject,
        description=description,
        customer_email=customer_email,
        customer_name=customer_name,
        customer_ref=customer_ref,
        status=status,
        priority=priority,
        category_id=category_id,
        assignee_id=assignee_id,
        created_at=created_at,
        first_response_at=first_response_at,
        resolved_at=resolved_at,
        closed_at=closed_at,
        content_hash=_hash(customer_key, created_at, subject, description),
    )
