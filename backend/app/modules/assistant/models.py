"""``ai_response_suggestions`` (P7-T5, migration 0013): the audit of every reply draft."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, updated_at, uuid_pk

OUTCOMES = ("answered", "insufficient_context", "llm_unavailable")
STATUSES = ("generated", "used", "discarded")


class ResponseSuggestion(Base):
    __tablename__ = "ai_response_suggestions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "ticket_id"], ["tickets.organization_id", "tickets.id"]
        ),
        ForeignKeyConstraint(
            ["organization_id", "requested_by"], ["users.organization_id", "users.id"]
        ),
        ForeignKeyConstraint(
            ["organization_id", "sent_message_id"],
            ["ticket_messages.organization_id", "ticket_messages.id"],
        ),
        Index(
            "ix_ai_response_suggestions_organization_id_ticket_id",
            "organization_id",
            "ticket_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    ticket_id: Mapped[uuid.UUID]
    requested_by: Mapped[uuid.UUID]
    query_text: Mapped[str] = mapped_column(Text)
    retrieved: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    outcome: Mapped[str] = mapped_column(Text)
    draft: Mapped[str | None] = mapped_column(Text)
    validation: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    llm_model: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'generated'"))
    sent_message_id: Mapped[uuid.UUID | None]
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    latency_ms: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
