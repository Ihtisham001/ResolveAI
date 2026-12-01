"""Organisations: the tenants (docs/DATABASE_DESIGN.md §3.1).

RLS: a session sees only the organisation bound to its transaction (``id = app.org_id``).
Public lookups by slug go through the ``auth_resolve_organization`` database function.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, Text, text
from sqlalchemy.dialects.postgresql import CITEXT, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, updated_at, uuid_pk


class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (
        # citext's ~ operator is case-insensitive, so the slug is cast to text for this check.
        CheckConstraint(r"slug::text ~ '^[a-z0-9-]{3,40}$'", name="slug_format"),
        CheckConstraint("char_length(btrim(name)) BETWEEN 1 AND 200", name="name_length"),
        CheckConstraint("char_length(timezone) BETWEEN 1 AND 64", name="timezone_length"),
        CheckConstraint("jsonb_typeof(settings) = 'object'", name="settings_is_object"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(CITEXT, unique=True)
    timezone: Mapped[str] = mapped_column(Text, server_default=text("'UTC'"))
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
