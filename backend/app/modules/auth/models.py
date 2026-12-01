"""Refresh-token sessions and invitations (docs/DATABASE_DESIGN.md §3.1, SECURITY_DESIGN.md §2).

Secrets are never stored. Refresh and invitation tokens are random 256-bit values given to the
client only; the database keeps their SHA-256 digest. The columns are ``bytea`` constrained to
exactly 32 bytes, so a plaintext token (text) cannot be stored by mistake.

Pre-authentication lookups (refresh by cookie, invitation acceptance by link) do not know the
organisation yet. They call ``auth_resolve_session_organization`` /
``auth_resolve_invitation_organization``, which return only the organisation id; the rest of
the work then runs under normal RLS.
"""

import uuid
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, INET
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, uuid_pk

TOKEN_HASH_BYTES = 32  # SHA-256


class AuthSession(Base):
    """One row per refresh token. Rotation inserts a new row in the same ``family_id`` and
    revokes the old one; presenting a revoked token revokes the whole family (reuse detection)."""

    __tablename__ = "auth_sessions"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "user_id"], ["users.organization_id", "users.id"]),
        CheckConstraint(
            f"octet_length(refresh_token_hash) = {TOKEN_HASH_BYTES}",
            name="refresh_token_hash_is_sha256",
        ),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        CheckConstraint(
            "user_agent IS NULL OR char_length(user_agent) <= 512", name="user_agent_length"
        ),
        Index(None, "user_id", postgresql_where=text("revoked_at IS NULL")),
        Index(None, "family_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    user_id: Mapped[uuid.UUID]
    refresh_token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    family_id: Mapped[uuid.UUID]
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    user_agent: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[IPv4Address | IPv6Address | None] = mapped_column(INET)
    created_at: Mapped[datetime] = created_at()


class Invitation(Base):
    """Single-use, expiring invitation to join an organisation with a role (FR-1.5)."""

    __tablename__ = "invitations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "invited_by"], ["users.organization_id", "users.id"]
        ),
        CheckConstraint(
            f"octet_length(token_hash) = {TOKEN_HASH_BYTES}", name="token_hash_is_sha256"
        ),
        CheckConstraint(
            "char_length(email::text) <= 254 AND strpos(email::text, '@') > 1", name="email_format"
        ),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        CheckConstraint(
            "accepted_at IS NULL OR accepted_at <= expires_at", name="accepted_before_expiry"
        ),
        Index("ix_invitations_organization_id_email", "organization_id", "email"),
        Index(None, "role_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    email: Mapped[str] = mapped_column(CITEXT)
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id"))
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    invited_by: Mapped[uuid.UUID]
    expires_at: Mapped[datetime]
    accepted_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created_at()
