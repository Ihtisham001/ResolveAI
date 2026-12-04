"""Ticket status transitions (docs/PRODUCT_REQUIREMENTS.md §4.1, FR-2.3).

    Open ──► In Progress ──► Pending ──► In Progress
      │           │              │
      │           ├──► Resolved ◄┘──► Closed
      │           │        │
      │           │        └──► Open   (customer reopen, within window)
      └──► Escalated ◄──────┘ (from Open / In Progress / Pending)
             └──► In Progress / Resolved

``TRANSITIONS`` is the whole table. Who may take which edge:

* **Staff** (``POST /tickets/{id}/status``): every edge except into Escalated (that is
  ``POST /tickets/{id}/escalate``, which needs a reason, FR-2.9) and Resolved → Open (a customer
  reopen, US-C5).
* **Customers**: Resolved → Open (reopen, within the organisation's window) and Resolved →
  Closed (confirming the resolution).
* **Automatic**: a customer reply moves Pending → In Progress (US-C4).

Closed is final. Anything else is ``409 Conflict``.
"""

from typing import Final

OPEN: Final = "open"
IN_PROGRESS: Final = "in_progress"
PENDING: Final = "pending"
RESOLVED: Final = "resolved"
CLOSED: Final = "closed"
ESCALATED: Final = "escalated"

TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    OPEN: frozenset({IN_PROGRESS, ESCALATED}),
    IN_PROGRESS: frozenset({PENDING, RESOLVED, ESCALATED}),
    PENDING: frozenset({IN_PROGRESS, RESOLVED, ESCALATED}),
    RESOLVED: frozenset({CLOSED, OPEN}),
    ESCALATED: frozenset({IN_PROGRESS, RESOLVED}),
    CLOSED: frozenset(),
}

# Edges that only have a dedicated route (or belong to the customer), never the staff status route.
_NOT_FOR_STAFF_STATUS: Final = frozenset({(RESOLVED, OPEN)})


def can_transition(current: str, target: str) -> bool:
    """Whether the table has the edge ``current -> target``."""
    return target in TRANSITIONS.get(current, frozenset())


def staff_may_set(current: str, target: str) -> bool:
    """Whether staff may move a ticket from ``current`` to ``target`` with the status route."""
    if target == ESCALATED:
        return False
    return can_transition(current, target) and (current, target) not in _NOT_FOR_STAFF_STATUS


# Targets of the staff status route, in the order the workspace offers them.
STAFF_STATUS_TARGETS: Final = (IN_PROGRESS, PENDING, RESOLVED, CLOSED)


def staff_next_statuses(current: str) -> list[str]:
    """The statuses staff may move ``current`` to with the status route (P4-T2), so the
    workspace offers only moves the route accepts."""
    return [target for target in STAFF_STATUS_TARGETS if staff_may_set(current, target)]


def can_escalate(current: str) -> bool:
    return can_transition(current, ESCALATED)


def customer_may_reopen(current: str) -> bool:
    return current == RESOLVED


def customer_may_close(current: str) -> bool:
    return current == RESOLVED


def customer_may_rate(current: str) -> bool:
    """Feedback (FR-2.11) rates a resolution: resolved or closed tickets only."""
    return current in {RESOLVED, CLOSED}


def customer_may_reply(current: str) -> bool:
    """Customers reply while the ticket is active; a resolved ticket is reopened instead."""
    return current in {OPEN, IN_PROGRESS, PENDING, ESCALATED}


def staff_may_reply_publicly(current: str) -> bool:
    return current != CLOSED


def customer_visible_status(status: str) -> str:
    """Escalation is internal: customers see an escalated ticket as In Progress (D-3.1)."""
    return IN_PROGRESS if status == ESCALATED else status
