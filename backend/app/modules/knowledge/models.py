"""``knowledge_articles`` (P7-T1, migration 0011)."""

import uuid
from datetime import datetime

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    Computed,
    DateTime,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, updated_at, uuid_pk

STATUSES = ("draft", "published", "archived")
INDEX_STATUSES = ("not_indexed", "queued", "indexed", "failed")
TITLE_MAX = 200
BODY_MAX = 100_000


class KnowledgeArticle(Base):
    __tablename__ = "knowledge_articles"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_knowledge_articles_organization_id_id"),
        ForeignKeyConstraint(
            ["organization_id", "category_id"],
            ["ticket_categories.organization_id", "ticket_categories.id"],
        ),
        ForeignKeyConstraint(
            ["organization_id", "author_id"], ["users.organization_id", "users.id"]
        ),
        ForeignKeyConstraint(
            ["organization_id", "updated_by"], ["users.organization_id", "users.id"]
        ),
        Index("ix_knowledge_articles_organization_id_status", "organization_id", "status"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    title: Mapped[str] = mapped_column(Text)
    body_markdown: Mapped[str] = mapped_column(Text)
    category_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(Text, server_default=text("'draft'"))
    # Optimistic locking: the bump_version trigger adds 1 on every UPDATE.
    version: Mapped[int] = mapped_column(
        Integer, server_default=text("1"), server_onupdate=FetchedValue()
    )
    index_status: Mapped[str] = mapped_column(Text, server_default=text("'not_indexed'"))
    author_id: Mapped[uuid.UUID]
    updated_by: Mapped[uuid.UUID]
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class KnowledgeChunk(Base):
    """``knowledge_chunks`` (P7-T2, migration 0012): a searchable piece of a published article."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "article_id"],
            ["knowledge_articles.organization_id", "knowledge_articles.id"],
        ),
        UniqueConstraint(
            "article_id",
            "article_version",
            "chunk_index",
            name="uq_knowledge_chunks_article_id_article_version_chunk_index",
        ),
        Index("ix_knowledge_chunks_organization_id_article_id", "organization_id", "article_id"),
        Index(
            "ix_knowledge_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_knowledge_chunks_content_tsv", "content_tsv", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    article_id: Mapped[uuid.UUID]
    article_version: Mapped[int] = mapped_column(Integer)
    chunk_index: Mapped[int] = mapped_column(Integer)
    heading_path: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[list[float]] = mapped_column(VECTOR(384))
    model_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ml_models.id"))
    content_tsv: Mapped[object] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english'::regconfig, ((heading_path || ' '::text) || content))"),
    )
    created_at: Mapped[datetime] = created_at()
