"""Daily ticket metrics and business insights (P10, migration 0016)."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, updated_at
from app.modules.tickets.models import _org_fk

ALL_SCOPE = "all"
INSIGHT_TYPES = ("volume_spike", "sentiment_shift", "resolution_time_increase")
INSIGHT_STATUSES = ("new", "acknowledged", "dismissed")
_SCOPE_VALID = "(scope_key = 'all' AND category_id IS NULL) OR scope_key = category_id::text"


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class DailyTicketMetric(Base):
    """One organisation, local day and scope; rebuilt by the nightly job."""

    __tablename__ = "daily_ticket_metrics"
    __table_args__ = (
        _org_fk(["category_id"], "ticket_categories"),
        CheckConstraint(_SCOPE_VALID, name="scope_valid"),
        CheckConstraint(
            "tickets_created >= 0 AND tickets_resolved >= 0 AND escalations >= 0 "
            "AND negative BETWEEN 0 AND analysed",
            name="counts_valid",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id"), primary_key=True
    )
    metric_date: Mapped[date] = mapped_column(Date, primary_key=True)
    scope_key: Mapped[str] = mapped_column(Text, primary_key=True)
    category_id: Mapped[uuid.UUID | None]
    tickets_created: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    tickets_resolved: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    median_resolution_seconds: Mapped[float | None] = mapped_column(Float)
    analysed: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    negative: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    escalations: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    computed_at: Mapped[datetime] = created_at()


class BusinessInsight(Base):
    """A detector finding with its evidence; never deleted by the app."""

    __tablename__ = "business_insights"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint(
            "organization_id",
            "insight_type",
            "metric",
            "scope_key",
            "current_start",
            "current_end",
            name="uq_business_insights_finding",
        ),
        _org_fk(["category_id"], "ticket_categories"),
        CheckConstraint(_in("insight_type", INSIGHT_TYPES), name="type_valid"),
        CheckConstraint(_SCOPE_VALID, name="scope_valid"),
        CheckConstraint(
            "baseline_start <= baseline_end AND baseline_end < current_start "
            "AND current_start <= current_end",
            name="periods_valid",
        ),
        CheckConstraint(
            _in("narrative_source", ("template", "llm")), name="narrative_source_valid"
        ),
        CheckConstraint(_in("status", INSIGHT_STATUSES), name="status_valid"),
        Index(
            "ix_business_insights_organization_id_status_current_end",
            "organization_id",
            "status",
            "current_end",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    insight_type: Mapped[str] = mapped_column(Text)
    metric: Mapped[str] = mapped_column(Text)
    scope_key: Mapped[str] = mapped_column(Text)
    category_id: Mapped[uuid.UUID | None]
    current_start: Mapped[date] = mapped_column(Date)
    current_end: Mapped[date] = mapped_column(Date)
    baseline_start: Mapped[date] = mapped_column(Date)
    baseline_end: Mapped[date] = mapped_column(Date)
    current_value: Mapped[float] = mapped_column(Float)
    baseline_value: Mapped[float] = mapped_column(Float)
    change_pct: Mapped[float | None] = mapped_column(Float)
    score: Mapped[float] = mapped_column(Float)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB)
    narrative: Mapped[str] = mapped_column(Text)
    narrative_source: Mapped[str] = mapped_column(Text, server_default=text("'template'"))
    detector_version: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'new'"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
