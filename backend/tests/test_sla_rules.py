"""SLA arithmetic (P9-T1, P9-T2) with a frozen "now": matching, due times and states."""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest

from app.modules.sla.rules import due_times, match_policy, target_state, ticket_sla

T0 = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
BILLING, SHIPPING = uuid.uuid4(), uuid.uuid4()


@dataclass
class Policy:
    priority: str
    category_id: uuid.UUID | None
    first_response_minutes: int = 60
    resolution_minutes: int = 480
    id: uuid.UUID = field(default_factory=uuid.uuid4)


@dataclass
class Ticket:
    created_at: datetime = T0
    status: str = "open"
    first_response_due_at: datetime | None = T0 + timedelta(hours=1)
    resolution_due_at: datetime | None = T0 + timedelta(hours=8)
    first_response_at: datetime | None = None
    first_resolved_at: datetime | None = None
    closed_at: datetime | None = None


HIGH = Policy("high", None)
HIGH_BILLING = Policy("high", BILLING)
LOW = Policy("low", None)


@pytest.mark.parametrize(
    ("priority", "category", "expected"),
    [
        ("high", BILLING, HIGH_BILLING),  # category-specific wins
        ("high", SHIPPING, HIGH),  # no policy for this category: the priority-only one
        ("high", None, HIGH),
        ("low", BILLING, LOW),
        ("medium", None, None),  # no policy for the priority
    ],
)
def test_matching(priority: str, category: uuid.UUID | None, expected: Policy | None) -> None:
    # Order must not matter: the specific policy wins wherever it is.
    for policies in ([HIGH, HIGH_BILLING, LOW], [HIGH_BILLING, LOW, HIGH]):
        assert match_policy(policies, priority, category) is expected


def test_due_times_count_calendar_minutes_from_creation() -> None:
    assert due_times(Policy("high", None, 90, 1440), T0) == (
        datetime(2026, 12, 10, 10, 30, tzinfo=UTC),
        datetime(2026, 12, 11, 9, 0, tzinfo=UTC),
    )


DUE = T0 + timedelta(minutes=100)


@pytest.mark.parametrize(
    ("now", "met_at", "closed_at", "expected"),
    [
        (T0 + timedelta(minutes=79), None, None, "on_track"),
        (T0 + timedelta(minutes=80), None, None, "at_risk"),  # exactly 80 % used
        (T0 + timedelta(minutes=99, seconds=59), None, None, "at_risk"),
        (DUE, None, None, "breached"),  # at the due instant
        (DUE + timedelta(days=3), DUE, None, "met"),  # met exactly on time
        (DUE + timedelta(days=3), DUE + timedelta(seconds=1), None, "breached"),  # one second late
        (DUE + timedelta(days=3), None, DUE - timedelta(minutes=1), None),  # closed early: n/a
        (DUE + timedelta(days=3), None, DUE + timedelta(minutes=1), "breached"),  # closed late
    ],
)
def test_target_states(
    now: datetime, met_at: datetime | None, closed_at: datetime | None, expected: str | None
) -> None:
    assert target_state(T0, DUE, met_at, now=now, closed_at=closed_at) == expected


def test_a_ticket_without_due_times_has_no_sla() -> None:
    ticket = Ticket(first_response_due_at=None, resolution_due_at=None)
    assert ticket_sla(ticket, now=T0) is None


def test_ticket_states_follow_its_milestones() -> None:
    now = T0 + timedelta(hours=7)  # first response overdue, resolution at 87.5 %
    sla = ticket_sla(Ticket(), now=now)
    assert sla is not None
    assert (sla.first_response.state, sla.resolution.state) == ("breached", "at_risk")

    answered = Ticket(first_response_at=T0 + timedelta(minutes=30))
    sla = ticket_sla(answered, now=now)
    assert sla is not None and sla.first_response.state == "met"

    resolved = Ticket(
        first_response_at=T0 + timedelta(minutes=30), first_resolved_at=T0 + timedelta(hours=9)
    )
    sla = ticket_sla(resolved, now=T0 + timedelta(days=2))
    assert sla is not None and sla.resolution.state == "breached"  # resolved, but late
    assert sla.resolution.met_at == T0 + timedelta(hours=9)


def test_met_at_tells_a_late_target_from_a_running_one() -> None:
    now = T0 + timedelta(hours=7)
    pending = ticket_sla(Ticket(), now=now)
    assert pending is not None
    assert pending.first_response.state == "breached" and pending.first_response.met_at is None
    assert pending.resolution.met_at is None

    late = T0 + timedelta(hours=2)  # due after one hour
    answered = ticket_sla(Ticket(first_response_at=late), now=now)
    assert answered is not None
    assert answered.first_response.state == "breached" and answered.first_response.met_at == late
    assert answered.resolution.met_at is None


def test_closing_counts_as_resolution_and_ends_an_unanswered_first_response() -> None:
    closed = Ticket(status="closed", closed_at=T0 + timedelta(minutes=30))
    sla = ticket_sla(closed, now=T0 + timedelta(days=5))
    assert sla is not None
    assert sla.first_response.state is None  # never answered, but closed before it was due
    assert sla.resolution.state == "met"  # closed within eight hours
    assert sla.resolution.met_at == T0 + timedelta(minutes=30)  # closing met it
    assert sla.first_response.met_at is None
