"""``ticket_embeddings`` (P6-T1, migration 0009): one vector per ticket.

The vector of the ticket's text (subject and description, which never change after creation) by
the registry's active embedding model. A ticket with no row, or with a row from a model that is
no longer active, is (re-)embedded by the worker's sweeper.
"""

import uuid
from datetime import datetime

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import ForeignKey, ForeignKeyConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, updated_at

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
