"""API shapes for similar tickets and ticket links (P6-T3, API_DESIGN "AI triage & similarity")."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.ai_triage.schemas import ModelRef
from app.modules.tickets.schemas import CategoryRef, Priority, Status, UserRef

LinkType = Literal["duplicate", "related"]
LinkStatus = Literal["confirmed", "rejected"]


class LinkedTicket(BaseModel):
    id: uuid.UUID
    reference: str
    subject: str
    status: Status
    priority: Priority
    category: CategoryRef | None
    created_at: datetime
    resolved_at: datetime | None
    latest_agent_reply: str | None = Field(
        description="Start of the latest public agent reply (at most 240 characters), if any"
    )


class LinkRef(BaseModel):
    id: uuid.UUID
    link_type: LinkType
    status: LinkStatus
    decided_by: UserRef | None
    decided_at: datetime


class SimilarTicket(BaseModel):
    ticket: LinkedTicket
    similarity: float = Field(description="Cosine similarity of the two tickets' embeddings")
    possible_duplicate: bool = Field(
        description="At or above the organisation's duplicate threshold, suggestions are on, "
        "and no agent has decided about this pair as a duplicate yet"
    )
    links: list[LinkRef] = Field(description="Agents' decisions about this pair")


class SimilarTickets(BaseModel):
    ticket_id: uuid.UUID
    state: Literal["ready", "pending", "unavailable"] = Field(
        description="ready; pending: this ticket has no embedding from the active model yet; "
        "unavailable: no active embedding model"
    )
    model: ModelRef | None
    duplicate_threshold: float
    suggestions_enabled: bool
    window_days: int
    items: list[SimilarTicket]


class TicketLinkOut(BaseModel):
    id: uuid.UUID
    ticket: LinkedTicket = Field(description="The other ticket of the pair")
    link_type: LinkType
    status: LinkStatus
    origin: Literal["suggestion", "manual"]
    similarity: float | None
    decided_by: UserRef | None
    decided_at: datetime


class TicketLinks(BaseModel):
    ticket_id: uuid.UUID
    items: list[TicketLinkOut] = Field(description="Confirmed links, newest decision first")


class CreateLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_ticket_id: uuid.UUID
    link_type: LinkType = "duplicate"
    origin: Literal["suggestion", "manual"] = "manual"


class RejectLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_ticket_id: uuid.UUID
    link_type: LinkType = "duplicate"
