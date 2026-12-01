"""Customer profiles (docs/DATABASE_DESIGN.md §3.1).

A customer may exist without a login (e.g. imported). When it has one, ``user_id`` points to a
user of the SAME organisation: the composite foreign key makes a cross-organisation link a
constraint violation.
"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import CITEXT
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, updated_at, uuid_pk


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("organization_id", "email"),
        UniqueConstraint("organization_id", "external_ref"),
        UniqueConstraint("user_id"),
        UniqueConstraint("organization_id", "id"),
        ForeignKeyConstraint(["organization_id", "user_id"], ["users.organization_id", "users.id"]),
        CheckConstraint(
            "email IS NULL OR (char_length(email::text) <= 254 AND strpos(email::text, '@') > 1)",
            name="email_format",
        ),
        # Every customer must be identifiable: by email, or by the importing system's reference.
        CheckConstraint("email IS NOT NULL OR external_ref IS NOT NULL", name="identifiable"),
        CheckConstraint(
            "full_name IS NULL OR char_length(full_name) <= 200", name="full_name_length"
        ),
        CheckConstraint("phone IS NULL OR char_length(phone) <= 50", name="phone_length"),
        CheckConstraint(
            "external_ref IS NULL OR char_length(external_ref) BETWEEN 1 AND 200",
            name="external_ref_length",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    user_id: Mapped[uuid.UUID | None]
    email: Mapped[str | None] = mapped_column(CITEXT)
    full_name: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    external_ref: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
