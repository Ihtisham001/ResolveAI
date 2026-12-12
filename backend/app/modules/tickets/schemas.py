"""Request/response bodies of the ticket API (P3-T3; API_DESIGN.md §2 "Tickets").

Customers and staff get different response models. The customer models simply have no field
for internal data (priority, assignee, internal notes, escalation), so nothing internal can be
serialised for a customer by mistake.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.modules.tickets.models import MAX_BODY_CHARS

Status = Literal["open", "in_progress", "pending", "resolved", "closed", "escalated"]
# What customers see and filter by: escalation is internal (D-3.1).
CustomerStatus = Literal["open", "in_progress", "pending", "resolved", "closed"]
# Targets of the staff status route (escalate has its own route; reopen is the customer's).
StaffStatusTarget = Literal["in_progress", "pending", "resolved", "closed"]
Priority = Literal["low", "medium", "high", "critical"]
Visibility = Literal["public", "internal"]

# Portal minimums (US-C2) and database maximums (migration 0003).
Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=200)]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=20, max_length=MAX_BODY_CHARS)
]
Body = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_BODY_CHARS)
]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
CategoryKey = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[a-z][a-z0-9_]{1,49}$")
]
CategoryName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Reference = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9]{1,10}-[0-9]{6,}$"
    ),
]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------------------ requests


class TicketCreate(_Request):
    subject: Subject
    description: Description
    category_id: uuid.UUID | None = None


class CustomerReply(_Request):
    body: Body


class Reopen(_Request):
    message: Body


# Feedback (P3-T6, FR-2.11): the limits of migration 0003's customer_feedback checks.
FeedbackComment = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]


class FeedbackCreate(_Request):
    rating: Annotated[int, Field(ge=1, le=5, strict=True)]
    comment: FeedbackComment | None = None


class TicketUpdate(_Request):
    """Staff changes. ``category_id: null`` clears the category; omitted fields stay."""

    priority: Priority | None = None
    category_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("provide priority and/or category_id")
        if "priority" in self.model_fields_set and self.priority is None:
            raise ValueError("priority cannot be null")
        return self


class StatusChange(_Request):
    status: StaffStatusTarget
    reason: Reason | None = None


class Assignment(_Request):
    """``"me"`` assigns the caller; ``null`` unassigns."""

    assignee_id: uuid.UUID | Literal["me"] | None


class Escalation(_Request):
    reason: Reason


class StaffMessageCreate(_Request):
    body: Body
    visibility: Visibility = "public"


class CategoryCreate(_Request):
    key: CategoryKey
    name: CategoryName


class CategoryUpdate(_Request):
    name: CategoryName | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if self.name is None and self.is_active is None:
            raise ValueError("provide name and/or is_active")
        return self


# ----------------------------------------------------------------------------- responses


class CategoryRef(BaseModel):
    id: uuid.UUID
    key: str
    name: str


class CategoryOut(CategoryRef):
    is_active: bool


class UserRef(BaseModel):
    id: uuid.UUID
    full_name: str


class CustomerRef(BaseModel):
    id: uuid.UUID
    full_name: str | None
    email: str | None


SlaState = Literal["on_track", "at_risk", "breached", "met"]


class SlaTargetOut(BaseModel):
    due_at: datetime
    state: SlaState | None = Field(
        description="None: the ticket was closed before this target was due, without meeting it"
    )
    met_at: datetime | None = Field(
        default=None,
        description=(
            "When the target was met, on time or late (a late one has state 'breached'); "
            "None while it is pending or no longer applies"
        ),
    )


class TicketSlaOut(BaseModel):
    """P9-T2: the ticket's SLA targets as of the response (FR-8.2, FR-8.3)."""

    first_response: SlaTargetOut
    resolution: SlaTargetOut


class StaffTicketSummary(BaseModel):
    id: uuid.UUID
    reference: str
    subject: str
    status: Status
    priority: Priority
    category: CategoryRef | None
    assignee: UserRef | None
    customer: CustomerRef
    escalated: bool
    version: int
    created_at: datetime
    updated_at: datetime
    sla: TicketSlaOut | None = Field(description="None: no SLA policy applies")


class StaffTicket(StaffTicketSummary):
    description: str
    priority_source: str
    category_source: str | None
    source: str
    reopen_count: int
    first_response_at: datetime | None
    first_resolved_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    next_statuses: list[StaffStatusTarget] = Field(
        description="The statuses POST /tickets/{id}/status accepts from the current one (P4-T2)"
    )
    can_escalate: bool = Field(
        description="Whether POST /tickets/{id}/escalate accepts the current status (P4-T3)"
    )


class CustomerTicketSummary(BaseModel):
    id: uuid.UUID
    reference: str
    subject: str
    status: CustomerStatus
    category: CategoryRef | None
    created_at: datetime
    updated_at: datetime


class FeedbackOut(BaseModel):
    """The customer's rating of a resolved or closed ticket (one per ticket, P3-T6)."""

    rating: int
    comment: str | None
    created_at: datetime


class CustomerTicket(CustomerTicketSummary):
    description: str
    resolved_at: datetime | None
    closed_at: datetime | None
    can_reopen: bool
    reopen_until: datetime | None
    # Rating is offered while the ticket is resolved or closed and has none yet.
    can_rate: bool
    feedback: FeedbackOut | None


class AttachmentOut(BaseModel):
    """A file attached to a message (P3-T5). Download it from
    ``/attachments/{id}/download`` (staff) or ``/portal/attachments/{id}/download``."""

    id: uuid.UUID
    filename: str
    content_type: Literal["image/png", "image/jpeg", "application/pdf", "text/plain"]
    size_bytes: int
    created_at: datetime


class StaffMessage(BaseModel):
    id: uuid.UUID
    ticket_id: uuid.UUID
    author_type: Literal["customer", "agent", "system"]
    author: UserRef | None
    visibility: Visibility
    body: str
    attachments: list[AttachmentOut]
    created_at: datetime


class CustomerMessage(BaseModel):
    """Public messages only; staff authors are shown by name."""

    id: uuid.UUID
    ticket_id: uuid.UUID
    author_type: Literal["customer", "agent", "system"]
    author_name: str | None
    body: str
    attachments: list[AttachmentOut]
    created_at: datetime


class TicketEventOut(BaseModel):
    id: uuid.UUID
    ticket_id: uuid.UUID
    event_type: str
    actor_type: str
    actor: UserRef | None
    from_value: dict[str, object] | None
    to_value: dict[str, object] | None
    metadata: dict[str, object]
    created_at: datetime
