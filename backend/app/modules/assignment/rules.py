"""Who gets a new ticket (P9-T3, FR-8.5). A pure function of the candidates; no I/O.

D-P9T3-1, in order:

1. **Eligible**: active staff who are available. Staff without a profile use the defaults:
   agents available, admins not (an admin opts in with a profile); capacity ``DEFAULT_CAPACITY``.
2. **Capacity**: open tickets (open, in progress, pending, escalated) below ``max_open_tickets``.
3. **Skill**: if the ticket has a category and someone eligible and under capacity has that skill,
   only they are considered; otherwise everyone eligible and under capacity (a category nobody
   covers must not leave tickets unassigned).
4. **Least loaded**, then **waited longest** since their last assignment (never assigned first),
   then user id, so the choice is deterministic.

Nobody left: the ticket stays unassigned for a person to pick up (manual assignment always works).
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

DEFAULT_CAPACITY = 10
OPEN_STATUSES = ("open", "in_progress", "pending", "escalated")


@dataclass(frozen=True)
class Candidate:
    user_id: uuid.UUID
    available: bool
    capacity: int
    open_tickets: int
    skills: frozenset[uuid.UUID]
    last_assigned_at: datetime | None


def default_available(role_key: str) -> bool:
    return role_key == "agent"


def choose(candidates: Iterable[Candidate], category_id: uuid.UUID | None) -> Candidate | None:
    pool = [c for c in candidates if c.available and c.open_tickets < c.capacity]
    if category_id is not None:
        skilled = [c for c in pool if category_id in c.skills]
        if skilled:
            pool = skilled
    if not pool:
        return None
    return min(
        pool,
        key=lambda c: (
            c.open_tickets,
            c.last_assigned_at is not None,
            c.last_assigned_at or datetime.min,
            c.user_id,
        ),
    )
