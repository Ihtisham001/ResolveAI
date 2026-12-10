"""``ticket_ai_analyses`` (P5-T8, migration 0008): one row per analysis run of a ticket.

Append-only for the app role. A ticket with no row is still waiting for analysis (there is no
``tickets.ai_status`` column; see the migration, D-P5T8-1).
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, uuid_pk

REASONS = ("created", "sweep", "manual", "import")  # "import": P11, migration 0017
STATUSES = ("success", "partial", "failed")
SENTIMENT_LABELS = ("negative", "neutral", "positive")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


class TicketAiAnalysis(Base):
    __tablename__ = "ticket_ai_analyses"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        ForeignKeyConstraint(
            ["organization_id", "ticket_id"], ["tickets.organization_id", "tickets.id"]
        ),
        CheckConstraint(_in("reason", REASONS), name="reason_valid"),
        CheckConstraint(_in("status", STATUSES), name="status_valid"),
        CheckConstraint(
            "(category_label IS NULL) = (category_confidence IS NULL) "
            "AND (category_label IS NULL) = (category_top_k IS NULL) "
            "AND (category_label IS NULL) = (needs_review IS NULL) "
            "AND (category_label IS NULL OR classifier_model_id IS NOT NULL)",
            name="category_complete",
        ),
        CheckConstraint("category_confidence BETWEEN 0 AND 1", name="category_confidence_range"),
        CheckConstraint("jsonb_typeof(category_top_k) = 'array'", name="category_top_k_is_array"),
        CheckConstraint("review_threshold BETWEEN 0 AND 1", name="review_threshold_range"),
        CheckConstraint(
            "(sentiment_label IS NULL) = (sentiment_score IS NULL) "
            "AND (sentiment_label IS NULL) = (sentiment_confidence IS NULL) "
            "AND (sentiment_label IS NULL OR sentiment_model_id IS NOT NULL)",
            name="sentiment_complete",
        ),
        CheckConstraint(_in("sentiment_label", SENTIMENT_LABELS), name="sentiment_label_valid"),
        CheckConstraint("sentiment_score BETWEEN -1 AND 1", name="sentiment_score_range"),
        CheckConstraint("sentiment_confidence BETWEEN 0 AND 1", name="sentiment_confidence_range"),
        CheckConstraint(
            "CASE status "
            "WHEN 'success' THEN category_label IS NOT NULL AND sentiment_label IS NOT NULL "
            "AND error IS NULL "
            "WHEN 'failed' THEN category_label IS NULL AND sentiment_label IS NULL "
            "AND error IS NOT NULL "
            "ELSE category_label IS NULL OR sentiment_label IS NULL END",
            name="status_matches_results",
        ),
        CheckConstraint("char_length(error) BETWEEN 1 AND 500", name="error_length"),
        CheckConstraint("latency_ms >= 0", name="latency_not_negative"),
        Index("ix_ticket_ai_analyses_ticket_id_created_at", "ticket_id", text("created_at DESC")),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    ticket_id: Mapped[uuid.UUID]
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    category_label: Mapped[str | None] = mapped_column(Text)
    category_confidence: Mapped[float | None] = mapped_column(Float(53))
    category_top_k: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True)  # None is SQL NULL, never a JSON null
    )
    needs_review: Mapped[bool | None]
    review_threshold: Mapped[float | None] = mapped_column(Float(53))
    classifier_model_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ml_models.id"))
    sentiment_label: Mapped[str | None] = mapped_column(Text)
    sentiment_score: Mapped[float | None] = mapped_column(Float(53))
    sentiment_confidence: Mapped[float | None] = mapped_column(Float(53))
    sentiment_model_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ml_models.id"))
    error: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = created_at()
