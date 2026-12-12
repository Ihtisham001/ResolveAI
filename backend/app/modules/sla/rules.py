"""SLA arithmetic (P9-T1, P9-T2; FR-8.1 to FR-8.3). Pure functions of their arguments and "now".

* **Matching** (DATABASE_DESIGN §3.4): the active policy for the ticket's priority and category,
  else the active policy for its priority with no category, else none.
* **Due times** count from the ticket's creation in calendar time (business-hours calendars are
  FR-8.7, an enhancement). A priority or category change recomputes them from the creation time
  with the policies active then; changing a policy affects new tickets only (PRD US-M2).
* **States** per target: ``met`` (done by the due time), ``breached`` (done late, or not done and
  past due), ``at_risk`` (not done, at least 80 % of the time used: FR-8.3), ``on_track``.
  A target that was never met stops applying when the ticket is closed before its due time.
  First response is met by the first public staff reply; resolution by the first resolution, or
  by closing (PRODUCT_REQUIREMENTS §6 counts both).
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol

AT_RISK_SHARE = 0.8
State = Literal["on_track", "at_risk", "breached", "met"]


class PolicyLike(Protocol):
    id: uuid.UUID
    priority: str
    category_id: uuid.UUID | None
    first_response_minutes: int
    resolution_minutes: int


class TicketLike(Protocol):
    created_at: datetime
    status: str
    first_response_due_at: datetime | None
    resolution_due_at: datetime | None
    first_response_at: datetime | None
    first_resolved_at: datetime | None
    closed_at: datetime | None


def match_policy[P: PolicyLike](
    policies: Iterable[P], priority: str, category_id: uuid.UUID | None
) -> P | None:
    """The category-specific policy for this priority, else the priority-only one, else None."""
    general = None
    for policy in policies:
        if policy.priority != priority:
            continue
        if category_id is not None and policy.category_id == category_id:
            return policy
        if policy.category_id is None:
            general = policy
    return general


def due_times(policy: PolicyLike, created_at: datetime) -> tuple[datetime, datetime]:
    return (
        created_at + timedelta(minutes=policy.first_response_minutes),
        created_at + timedelta(minutes=policy.resolution_minutes),
    )


def target_state(
    created_at: datetime,
    due: datetime,
    met_at: datetime | None,
    *,
    now: datetime,
    closed_at: datetime | None = None,
) -> State | None:
    """One target's state; None when it no longer applies (closed early without meeting it)."""
    if met_at is not None:
        return "met" if met_at <= due else "breached"
    if closed_at is not None:
        if closed_at < due:
            return None
        return "breached"
    if now >= due:
        return "breached"
    if now >= created_at + (due - created_at) * AT_RISK_SHARE:
        return "at_risk"
    return "on_track"


@dataclass(frozen=True)
class TargetStatus:
    due_at: datetime
    state: State | None
    # When the target was met (on time or late); None while it is still pending or no longer
    # applies. A "breached" target with ``met_at`` is settled history, not a running clock.
    met_at: datetime | None = None


@dataclass(frozen=True)
class TicketSla:
    first_response: TargetStatus
    resolution: TargetStatus


def ticket_sla(ticket: TicketLike, *, now: datetime) -> TicketSla | None:
    """Both targets of a ticket that has an SLA, else None."""
    if ticket.first_response_due_at is None or ticket.resolution_due_at is None:
        return None
    closed = ticket.closed_at if ticket.status == "closed" else None
    resolved = ticket.first_resolved_at or closed
    return TicketSla(
        first_response=TargetStatus(
            ticket.first_response_due_at,
            target_state(
                ticket.created_at,
                ticket.first_response_due_at,
                ticket.first_response_at,
                now=now,
                closed_at=closed,
            ),
            ticket.first_response_at,
        ),
        resolution=TargetStatus(
            ticket.resolution_due_at,
            target_state(ticket.created_at, ticket.resolution_due_at, resolved, now=now),
            resolved,
        ),
    )
