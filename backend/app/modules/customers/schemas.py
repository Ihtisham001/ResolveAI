"""Customer profile for staff (P4-T3b, FR-2.12; API_DESIGN.md §2 "Customers")."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class TicketCounts(BaseModel):
    total: int
    open: int = Field(description="Open, In progress, Pending or Escalated")
    resolved: int = Field(description="Resolved or Closed")


class RecentRating(BaseModel):
    ticket_id: uuid.UUID
    reference: str
    subject: str
    rating: int
    comment: str | None
    created_at: datetime


class Csat(BaseModel):
    """Past CSAT as PRODUCT_REQUIREMENTS.md §6 defines it: ratings of 4 or 5 count as satisfied."""

    ratings: int
    satisfied: int
    average: float | None = Field(description="Mean rating (1-5), or null without ratings")
    recent: list[RecentRating] = Field(description="The latest ratings, newest first (up to 5)")


class CustomerProfile(BaseModel):
    id: uuid.UUID
    full_name: str | None
    email: str | None
    phone: str | None
    external_ref: str | None
    has_portal_account: bool
    created_at: datetime
    tickets: TicketCounts
    csat: Csat
