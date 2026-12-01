"""Security/admin audit log (docs/DATABASE_DESIGN.md §3.4, SECURITY_DESIGN.md §8).

Append-only:
* the application role has INSERT and SELECT only (no UPDATE/DELETE privilege, no such policies);
* a trigger rejects UPDATE, DELETE and TRUNCATE for every role, including the owner;
* ``organization_id`` may be NULL for pre-authentication events (e.g. a failed login for an unknown
  organisation). Such rows can be written from any context but are never readable by the app.

``metadata`` may not contain keys that look like credentials (password, token, secret, api key,
authorization, cookie) at any depth. That is a backstop: callers must still never log sensitive
values (SECURITY_DESIGN.md §8).
"""

import uuid
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Text, text
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, uuid_pk

SENSITIVE_KEY_PATTERN = "pass(word|wd)?|secret|token|api_?key|authori[sz]ation|cookie"


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "actor_user_id"], ["users.organization_id", "users.id"]
        ),
        CheckConstraint(r"action ~ '^[a-z][a-z0-9_.]{2,63}$'", name="action_format"),
        CheckConstraint(
            r"entity_type IS NULL OR entity_type ~ '^[a-z][a-z0-9_]{1,63}$'",
            name="entity_type_format",
        ),
        CheckConstraint("entity_id IS NULL OR entity_type IS NOT NULL", name="entity_id_has_type"),
        # An actor always belongs to an organisation; pre-auth events have neither.
        CheckConstraint(
            "actor_user_id IS NULL OR organization_id IS NOT NULL", name="actor_has_organization"
        ),
        CheckConstraint("jsonb_typeof(metadata) = 'object'", name="metadata_is_object"),
        CheckConstraint(
            'NOT (metadata @? \'$.** ? (@.type() == "object").keyvalue() ? '
            f'(@.key like_regex "{SENSITIVE_KEY_PATTERN}" flag "i")\')',
            name="metadata_has_no_sensitive_keys",
        ),
        Index(
            "ix_audit_logs_organization_id_created_at", "organization_id", text("created_at DESC")
        ),
        Index(None, "actor_user_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id"))
    actor_user_id: Mapped[uuid.UUID | None]
    action: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str | None] = mapped_column(Text)
    entity_id: Mapped[uuid.UUID | None]
    ip: Mapped[IPv4Address | IPv6Address | None] = mapped_column(INET)
    # "metadata" is reserved on declarative classes, hence the attribute name.
    details: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = created_at()
