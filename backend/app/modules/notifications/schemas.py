"""In-app notification bodies (P4-T4, FR-2.13; API_DESIGN.md §2 "Notifications")."""

import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

NotificationType = Literal[
    "ticket_assigned", "customer_replied", "ticket_escalated", "sla_at_risk", "sla_breached"
]
MAX_READ_IDS = 100


class ActorRef(BaseModel):
    id: uuid.UUID
    full_name: str


class NotificationOut(BaseModel):
    """A pointer to a ticket: identifiers and names only, never message text (SECURITY §6)."""

    id: uuid.UUID
    type: NotificationType
    ticket_id: uuid.UUID
    reference: str
    actor: ActorRef | None = Field(description="Who caused it, or null if no longer known")
    read_at: datetime | None
    created_at: datetime


class UnreadCount(BaseModel):
    unread: int


class MarkRead(BaseModel):
    """Mark the caller's notifications read: the listed ``ids``, or ``all`` of them."""

    model_config = ConfigDict(extra="forbid")

    ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_READ_IDS)] | None = None
    all: bool = False

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if (self.ids is None) == (not self.all):
            raise ValueError("give either ids or all: true")
        return self
