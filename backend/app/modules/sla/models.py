"""SLA policies (P9-T1, FR-8.1; migration 0014). Never deleted: deactivated instead."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, updated_at, uuid_pk
from app.modules.tickets.models import TICKET_PRIORITIES, _in, _org_fk

MAX_MINUTES = 525_600  # one year


class SlaPolicy(Base):
    __tablename__ = "sla_policies"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        _org_fk(["category_id"], "ticket_categories"),
        CheckConstraint("char_length(btrim(name)) BETWEEN 1 AND 100", name="name_length"),
        CheckConstraint(_in("priority", TICKET_PRIORITIES), name="priority_valid"),
        CheckConstraint(
            f"first_response_minutes > 0 AND first_response_minutes <= {MAX_MINUTES}",
            name="first_response_positive",
        ),
        CheckConstraint(
            f"resolution_minutes > first_response_minutes AND resolution_minutes <= {MAX_MINUTES}",
            name="resolution_after_first_response",
        ),
        # One active policy per priority and category (or none): the matching is unambiguous.
        Index(
            "uq_sla_policies_active_target",
            "organization_id",
            "priority",
            text("COALESCE(category_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(Text)
    category_id: Mapped[uuid.UUID | None]
    first_response_minutes: Mapped[int] = mapped_column(Integer)
    resolution_minutes: Mapped[int] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
