"""Agent profiles and skills (P9-T3, migration 0015)."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, SmallInteger, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, updated_at
from app.modules.tickets.models import _org_fk


class AgentProfile(Base):
    """Capacity and availability of one staff member; never deleted."""

    __tablename__ = "agent_profiles"
    __table_args__ = (
        _org_fk(["user_id"], "users"),
        CheckConstraint("max_open_tickets BETWEEN 1 AND 500", name="capacity_range"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    max_open_tickets: Mapped[int] = mapped_column(Integer, server_default=text("10"))
    is_available: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class AgentSkill(Base):
    """A category one staff member handles; the set is replaced as a whole."""

    __tablename__ = "agent_skills"
    __table_args__ = (
        _org_fk(["user_id"], "users"),
        _org_fk(["category_id"], "ticket_categories"),
        CheckConstraint("proficiency BETWEEN 1 AND 5", name="proficiency_range"),
        Index("ix_agent_skills_organization_id_category_id", "organization_id", "category_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    category_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    proficiency: Mapped[int] = mapped_column(SmallInteger, server_default=text("3"))
    created_at: Mapped[datetime] = created_at()
