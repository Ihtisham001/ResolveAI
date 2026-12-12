"""Tickets and their conversation, history, attachments and feedback (docs/DATABASE_DESIGN.md §3.2).

P3-T2. Every table belongs to one organisation (RLS, migration 0003). References between rows use
composite foreign keys ``(organization_id, x_id)``, so pointing at another organisation's row is a
constraint violation, not just a filtered read.

Columns of later phases (SLA due times and breaches: Phase 9; ``ai_status`` and message
sentiment: Phase 5; AI reply suggestions: Phase 7) are added by those phases' migrations
(D-P3T2-1).
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Computed,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.schema import CheckConstraint

from app.core.database import Base
from app.core.models import created_at, updated_at, uuid_pk

TICKET_STATUSES = ("open", "in_progress", "pending", "resolved", "closed", "escalated")
TICKET_PRIORITIES = ("low", "medium", "high", "critical")
PRIORITY_SOURCES = ("default", "ai", "agent", "rule")
# "customer": chosen by the customer at creation (P3-T3, D-P3T3-2; migration 0004).
CATEGORY_SOURCES = ("ai", "agent", "import", "customer")
TICKET_SOURCES = ("portal", "import", "api")
MESSAGE_AUTHOR_TYPES = ("customer", "agent", "system")
MESSAGE_VISIBILITIES = ("public", "internal")
EVENT_ACTOR_TYPES = ("user", "ai", "system")
ATTACHMENT_CONTENT_TYPES = ("image/png", "image/jpeg", "application/pdf", "text/plain")
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024  # FR-2.7 default; the service may enforce less
NOTIFICATION_TYPES = (
    "ticket_assigned",
    "customer_replied",
    "ticket_escalated",
    "sla_at_risk",  # P9-T2 (migration 0014)
    "sla_breached",
)
SHA256_BYTES = 32
MAX_BODY_CHARS = 10_000
# CSAT counts ratings of 4 or 5 as satisfied (PRODUCT_REQUIREMENTS.md §6).
SATISFIED_RATING = 4


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _org_fk(columns: list[str], table: str) -> ForeignKeyConstraint:
    """Composite FK ``(organization_id, *columns) -> table(organization_id, id)``."""
    return ForeignKeyConstraint(
        ["organization_id", *columns], [f"{table}.organization_id", f"{table}.id"]
    )


class TicketCategory(Base):
    """Per-organisation categories; the 8 defaults are seeded at organisation creation."""

    __tablename__ = "ticket_categories"
    __table_args__ = (
        UniqueConstraint("organization_id", "key"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint(r"key ~ '^[a-z][a-z0-9_]{1,49}$'", name="key_format"),
        CheckConstraint("char_length(btrim(name)) BETWEEN 1 AND 100", name="name_length"),
        CheckConstraint(
            "ml_label IS NULL OR char_length(ml_label) BETWEEN 1 AND 100", name="ml_label_length"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    key: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    ml_label: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class TicketSequence(Base):
    """Ticket numbering per organisation: ``{prefix}-{next_value:06d}`` (D-P3T2-3)."""

    __tablename__ = "ticket_sequences"
    __table_args__ = (
        CheckConstraint("prefix ~ '^[A-Z0-9]{1,10}$'", name="prefix_format"),
        CheckConstraint("next_value >= 1", name="next_value_positive"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id"), primary_key=True
    )
    prefix: Mapped[str] = mapped_column(Text)
    next_value: Mapped[int] = mapped_column(BigInteger, server_default=text("1"))
    created_at: Mapped[datetime] = created_at()


class Ticket(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        UniqueConstraint("organization_id", "reference"),
        UniqueConstraint("organization_id", "external_ref"),
        UniqueConstraint("organization_id", "id"),
        _org_fk(["customer_id"], "customers"),
        _org_fk(["category_id"], "ticket_categories"),
        _org_fk(["assignee_id"], "users"),
        CheckConstraint(r"reference ~ '^[A-Z0-9]{1,10}-[0-9]{6,}$'", name="reference_format"),
        # Backstops; the API enforces the portal's stricter minimums (US-C2).
        CheckConstraint("char_length(btrim(subject)) BETWEEN 1 AND 200", name="subject_length"),
        CheckConstraint(
            f"char_length(btrim(description)) BETWEEN 1 AND {MAX_BODY_CHARS}",
            name="description_length",
        ),
        CheckConstraint(_in("status", TICKET_STATUSES), name="status_valid"),
        CheckConstraint(_in("priority", TICKET_PRIORITIES), name="priority_valid"),
        CheckConstraint(_in("priority_source", PRIORITY_SOURCES), name="priority_source_valid"),
        CheckConstraint(
            f"category_source IS NULL OR {_in('category_source', CATEGORY_SOURCES)}",
            name="category_source_valid",
        ),
        CheckConstraint(
            "(category_id IS NULL) = (category_source IS NULL)", name="category_has_source"
        ),
        CheckConstraint(_in("source", TICKET_SOURCES), name="source_valid"),
        CheckConstraint("reopen_count >= 0", name="reopen_count_not_negative"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint(
            "status <> 'resolved' OR resolved_at IS NOT NULL", name="resolved_has_time"
        ),
        CheckConstraint("status <> 'closed' OR closed_at IS NOT NULL", name="closed_has_time"),
        CheckConstraint("status <> 'escalated' OR escalated", name="escalated_is_flagged"),
        CheckConstraint(
            "external_ref IS NULL OR char_length(external_ref) BETWEEN 1 AND 200",
            name="external_ref_length",
        ),
        CheckConstraint(
            f"content_hash IS NULL OR octet_length(content_hash) = {SHA256_BYTES}",
            name="content_hash_is_sha256",
        ),
        Index(
            "ix_tickets_organization_id_status_priority", "organization_id", "status", "priority"
        ),
        Index(
            "ix_tickets_organization_id_assignee_id_status",
            "organization_id",
            "assignee_id",
            "status",
        ),
        Index("ix_tickets_organization_id_created_at", "organization_id", text("created_at DESC")),
        Index(
            "ix_tickets_organization_id_customer_id_created_at",
            "organization_id",
            "customer_id",
            text("created_at DESC"),
        ),
        # P3-T4 (migration 0005): lists sorted by last update, staff and portal.
        Index(
            "ix_tickets_organization_id_updated_at",
            "organization_id",
            text("updated_at DESC"),
            text("id DESC"),
        ),
        Index(
            "ix_tickets_organization_id_customer_id_updated_at",
            "organization_id",
            "customer_id",
            text("updated_at DESC"),
            text("id DESC"),
        ),
        Index(
            "ix_tickets_organization_id_category_id_created_at",
            "organization_id",
            "category_id",
            "created_at",
        ),
        Index("ix_tickets_search_vector", "search_vector", postgresql_using="gin"),
        # P9 (migration 0014): SLA due times; the policy is the organisation's own.
        _org_fk(["sla_policy_id"], "sla_policies"),
        CheckConstraint(
            "(sla_policy_id IS NULL) = (first_response_due_at IS NULL) "
            "AND (sla_policy_id IS NULL) = (resolution_due_at IS NULL)",
            name="sla_due_times_together",
        ),
        Index(
            "ix_tickets_organization_id_sla_next_due_at", "organization_id", "sla_next_due_at", "id"
        ),
        # P11 (migration 0017): which import created a ticket, and the import duplicate check.
        _org_fk(["import_job_id"], "import_jobs"),
        CheckConstraint(
            "import_job_id IS NULL OR source = 'import'", name="import_job_only_for_imports"
        ),
        Index(
            "ix_tickets_organization_id_import_job_id",
            "organization_id",
            "import_job_id",
            postgresql_where=text("import_job_id IS NOT NULL"),
        ),
        Index(
            "ix_tickets_organization_id_content_hash",
            "organization_id",
            "content_hash",
            postgresql_where=text("content_hash IS NOT NULL"),
        ),
        Index(
            "ix_tickets_subject_trgm",
            "subject",
            postgresql_using="gin",
            postgresql_ops={"subject": "gin_trgm_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    reference: Mapped[str] = mapped_column(Text)
    customer_id: Mapped[uuid.UUID]
    subject: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'open'"))
    priority: Mapped[str] = mapped_column(Text, server_default=text("'medium'"))
    priority_source: Mapped[str] = mapped_column(Text, server_default=text("'default'"))
    category_id: Mapped[uuid.UUID | None]
    category_source: Mapped[str | None] = mapped_column(Text)
    assignee_id: Mapped[uuid.UUID | None]
    first_response_at: Mapped[datetime | None]
    first_resolved_at: Mapped[datetime | None]
    resolved_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    reopen_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    escalated: Mapped[bool] = mapped_column(server_default=text("false"))
    source: Mapped[str] = mapped_column(Text, server_default=text("'portal'"))
    external_ref: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    import_job_id: Mapped[uuid.UUID | None]
    sla_policy_id: Mapped[uuid.UUID | None]
    first_response_due_at: Mapped[datetime | None]
    resolution_due_at: Mapped[datetime | None]
    # The earliest SLA target not met yet (NULL: none, or resolved/closed: migration 0018);
    # maintained by PostgreSQL.
    sla_next_due_at: Mapped[datetime | None] = mapped_column(
        Computed(
            "CASE WHEN status = ANY (ARRAY['resolved'::text, 'closed'::text]) "
            "THEN NULL::timestamp with time zone "
            "ELSE LEAST(CASE WHEN first_response_at IS NULL THEN first_response_due_at "
            "ELSE NULL::timestamp with time zone END, CASE WHEN first_resolved_at IS NULL "
            "THEN resolution_due_at ELSE NULL::timestamp with time zone END) END",
            persisted=True,
        )
    )
    # Optimistic locking (D-P3T2-2): the bump_ticket_version trigger adds 1 on every UPDATE.
    version: Mapped[int] = mapped_column(
        Integer, server_default=text("1"), server_onupdate=FetchedValue()
    )
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english'::regconfig, subject), 'A'::\"char\") || "
            "setweight(to_tsvector('english'::regconfig, description), 'B'::\"char\")",
            persisted=True,
        ),
    )
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class TicketMessage(Base):
    """Conversation entries. Internal notes are messages with ``visibility = 'internal'``.

    Immutable once written: the app role has no UPDATE or DELETE (D-P3T2-5).
    """

    __tablename__ = "ticket_messages"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        _org_fk(["ticket_id"], "tickets"),
        _org_fk(["author_user_id"], "users"),
        CheckConstraint(_in("author_type", MESSAGE_AUTHOR_TYPES), name="author_type_valid"),
        CheckConstraint(_in("visibility", MESSAGE_VISIBILITIES), name="visibility_valid"),
        CheckConstraint(
            "visibility = 'public' OR author_type <> 'customer'",
            name="customers_write_public_only",
        ),
        CheckConstraint(
            f"char_length(btrim(body)) BETWEEN 1 AND {MAX_BODY_CHARS}", name="body_length"
        ),
        Index("ix_ticket_messages_ticket_id_created_at", "ticket_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    ticket_id: Mapped[uuid.UUID]
    author_user_id: Mapped[uuid.UUID | None]  # NULL: system or imported message
    author_type: Mapped[str] = mapped_column(Text)
    visibility: Mapped[str] = mapped_column(Text, server_default=text("'public'"))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class Attachment(Base):
    """File metadata; the bytes live in storage under a random key (P3-T5)."""

    __tablename__ = "attachments"
    __table_args__ = (
        UniqueConstraint("storage_key"),
        UniqueConstraint("organization_id", "id"),
        _org_fk(["ticket_id"], "tickets"),
        _org_fk(["message_id"], "ticket_messages"),
        _org_fk(["uploaded_by"], "users"),
        CheckConstraint(_in("content_type", ATTACHMENT_CONTENT_TYPES), name="content_type_allowed"),
        CheckConstraint(
            f"size_bytes BETWEEN 1 AND {MAX_ATTACHMENT_BYTES}", name="size_within_limit"
        ),
        CheckConstraint(f"octet_length(sha256) = {SHA256_BYTES}", name="sha256_length"),
        CheckConstraint(
            "char_length(btrim(original_filename)) BETWEEN 1 AND 255",
            name="original_filename_length",
        ),
        CheckConstraint(r"storage_key ~ '^[A-Za-z0-9/_-]{16,200}$'", name="storage_key_format"),
        Index(None, "ticket_id"),
        Index(None, "message_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    ticket_id: Mapped[uuid.UUID]
    message_id: Mapped[uuid.UUID]  # every attachment belongs to a message (migration 0006)
    storage_key: Mapped[str] = mapped_column(Text)
    original_filename: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[bytes] = mapped_column(LargeBinary)
    uploaded_by: Mapped[uuid.UUID | None]  # NULL: imported
    created_at: Mapped[datetime] = created_at()


class TicketEvent(Base):
    """Immutable ticket history (FR-2.6): no UPDATE/DELETE privilege, and a trigger rejects
    UPDATE, DELETE and TRUNCATE even for the owner."""

    __tablename__ = "ticket_events"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        _org_fk(["ticket_id"], "tickets"),
        _org_fk(["actor_user_id"], "users"),
        CheckConstraint(_in("actor_type", EVENT_ACTOR_TYPES), name="actor_type_valid"),
        CheckConstraint(
            "actor_type <> 'user' OR actor_user_id IS NOT NULL", name="user_actor_is_known"
        ),
        CheckConstraint(r"event_type ~ '^[a-z][a-z_]{2,49}$'", name="event_type_format"),
        CheckConstraint(
            "from_value IS NULL OR jsonb_typeof(from_value) = 'object'",
            name="from_value_is_object",
        ),
        CheckConstraint(
            "to_value IS NULL OR jsonb_typeof(to_value) = 'object'", name="to_value_is_object"
        ),
        CheckConstraint("jsonb_typeof(metadata) = 'object'", name="metadata_is_object"),
        Index("ix_ticket_events_ticket_id_created_at", "ticket_id", "created_at"),
        Index(
            "ix_ticket_events_organization_id_event_type_created_at",
            "organization_id",
            "event_type",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    ticket_id: Mapped[uuid.UUID]
    actor_user_id: Mapped[uuid.UUID | None]
    actor_type: Mapped[str] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(Text)
    # none_as_null: Python None is SQL NULL (the checks reject a JSON 'null' value).
    from_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    to_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = created_at()


class CustomerFeedback(Base):
    """One rating per ticket (FR-2.11): the unique ticket_id makes a second one a conflict."""

    __tablename__ = "customer_feedback"
    __table_args__ = (
        UniqueConstraint("ticket_id"),
        UniqueConstraint("organization_id", "id"),
        _org_fk(["ticket_id"], "tickets"),
        _org_fk(["customer_id"], "customers"),
        CheckConstraint("rating BETWEEN 1 AND 5", name="rating_range"),
        CheckConstraint("comment IS NULL OR char_length(comment) <= 2000", name="comment_length"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    ticket_id: Mapped[uuid.UUID]
    customer_id: Mapped[uuid.UUID]
    rating: Mapped[int] = mapped_column(SmallInteger)
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
