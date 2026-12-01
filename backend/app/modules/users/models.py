"""Users, roles and permissions (docs/DATABASE_DESIGN.md §3.1, SECURITY_DESIGN.md §3).

* ``permissions`` is a global catalogue and ``roles`` with ``organization_id IS NULL`` are system
  roles shared by every organisation. Both, and ``role_permissions``, are seeded and maintained by
  migrations: the application role may only read them.
* A user's role must be a system role or a role of the user's own organisation. A plain foreign
  key cannot express that (system roles have no organisation), so a trigger enforces it.
* Permission checks live in the application (P2-T4), never in these models.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.models import created_at, updated_at, uuid_pk

role_permissions = Table(
    "role_permissions",
    Base.metadata,
    Column("role_id", ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_id", ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
    Index(None, "permission_id"),
)


class Permission(Base):
    __tablename__ = "permissions"
    __table_args__ = (CheckConstraint(r"key ~ '^[a-z_]+(\.[a-z_]+){1,3}$'", name="key_format"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    key: Mapped[str] = mapped_column(Text, unique=True)
    description: Mapped[str] = mapped_column(Text)


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (
        # One key per organisation; system roles (organization_id NULL) are unique among themselves.
        UniqueConstraint("organization_id", "key", postgresql_nulls_not_distinct=True),
        CheckConstraint(r"key ~ '^[a-z][a-z0-9_]{1,39}$'", name="key_format"),
        CheckConstraint("char_length(btrim(name)) BETWEEN 1 AND 100", name="name_length"),
        CheckConstraint("is_system = (organization_id IS NULL)", name="system_roles_are_shared"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id"))
    key: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    is_system: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()

    permissions: Mapped[list[Permission]] = relationship(secondary=role_permissions, lazy="raise")


class User(Base):
    """Everyone who can log in: customers, agents and admins. Never hard-deleted (``status``)."""

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("organization_id", "email"),
        # Target for composite foreign keys from other tenant tables.
        UniqueConstraint("organization_id", "id"),
        CheckConstraint(
            "char_length(email::text) <= 254 AND strpos(email::text, '@') > 1", name="email_format"
        ),
        # Only Argon2id hashes can be stored, never a plaintext password (SECURITY_DESIGN.md §2).
        CheckConstraint(
            r"password_hash ~ '^\$argon2id\$v=[0-9]+\$[^$]+\$[^$]+\$[^$]+$'",
            name="password_hash_is_argon2id",
        ),
        CheckConstraint("char_length(btrim(full_name)) BETWEEN 1 AND 200", name="full_name_length"),
        CheckConstraint("status IN ('active', 'disabled')", name="status_valid"),
        CheckConstraint("failed_login_count >= 0", name="failed_login_count_non_negative"),
        CheckConstraint("permissions_version >= 1", name="permissions_version_positive"),
        Index(None, "role_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    email: Mapped[str] = mapped_column(CITEXT)
    password_hash: Mapped[str] = mapped_column(Text)
    full_name: Mapped[str] = mapped_column(Text)
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'active'"))
    failed_login_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    locked_until: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    # JWT "pv" claim (SECURITY_DESIGN.md §2): increment to invalidate the user's access tokens.
    permissions_version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()

    role: Mapped[Role] = relationship(lazy="raise")
