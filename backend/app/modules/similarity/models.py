"""``ticket_embeddings`` (P6-T1, migration 0009): one vector per ticket.

The vector of the ticket's text (subject and description, which never change after creation) by
the registry's active embedding model. A ticket with no row, or with a row from a model that is
no longer active, is (re-)embedded by the worker's sweeper.
"""

import uuid
from datetime import datetime

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import REAL, DateTime, ForeignKey, ForeignKeyConstraint, Index, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, updated_at, uuid_pk

DIMENSION = 384  # the pinned embedder's output (ml_runtime/models.lock.json)


class TicketEmbedding(Base):
    __tablename__ = "ticket_embeddings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "ticket_id"], ["tickets.organization_id", "tickets.id"]
        ),
        Index(
            "ix_ticket_embeddings_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_ticket_embeddings_organization_id", "organization_id"),
    )

    ticket_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    model_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ml_models.id"))
    embedding: Mapped[list[float]] = mapped_column(VECTOR(DIMENSION))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class TicketLink(Base):
    """``ticket_links`` (P6-T3, migration 0010): an agent's decision about two tickets.

    ``confirmed`` links (``duplicate`` or ``related``) and ``rejected`` duplicate suggestions.
    One row per unordered pair and type (unique index in the migration); never deleted.
    """

    __tablename__ = "ticket_links"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "source_ticket_id"], ["tickets.organization_id", "tickets.id"]
        ),
        ForeignKeyConstraint(
            ["organization_id", "target_ticket_id"], ["tickets.organization_id", "tickets.id"]
        ),
        ForeignKeyConstraint(
            ["organization_id", "decided_by"], ["users.organization_id", "users.id"]
        ),
        Index(
            "uq_ticket_links_pair",
            "organization_id",
            func.least(text("source_ticket_id"), text("target_ticket_id")),
            func.greatest(text("source_ticket_id"), text("target_ticket_id")),
            "link_type",
            unique=True,
        ),
        Index(
            "ix_ticket_links_organization_id_source_ticket_id",
            "organization_id",
            "source_ticket_id",
        ),
        Index(
            "ix_ticket_links_organization_id_target_ticket_id",
            "organization_id",
            "target_ticket_id",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    source_ticket_id: Mapped[uuid.UUID]
    target_ticket_id: Mapped[uuid.UUID]
    link_type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(Text)
    similarity: Mapped[float | None] = mapped_column(REAL)
    decided_by: Mapped[uuid.UUID]
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
