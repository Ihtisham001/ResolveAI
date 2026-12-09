"""Knowledge base search index: ``knowledge_chunks`` (P7-T2, FR-6.2, DATABASE_DESIGN §3.4).

* The article's ``version`` now moves only when its content changes (title, body, category,
  status), not when the worker records indexing progress in ``index_status``; otherwise indexing
  would make every open editor's If-Match stale.
* ``knowledge_chunks``: one row per section piece of a published article at one version, with its
  heading path, text, token count and 384-d vector from one ``ml_models`` row. ``content_tsv`` is
  generated (English full text of heading path + text, GIN). HNSW ``vector_cosine_ops`` like
  ``ticket_embeddings``. Chunks are derived data: the worker replaces an article's chunks
  wholesale (DELETE + INSERT) when it re-indexes or unpublishes it. Forced RLS, composite FK to the
  same organisation's article.
* ``kb_articles_to_index``: SECURITY DEFINER lookup for the worker's sweeper. It returns only
  (organisation id, article id) pairs: published articles with no chunks for their current
  version from the active embedding model, and unpublished articles that still have chunks. The
  job then binds that organisation and works under RLS. Owner-only SELECT policies back it.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

from app.core.tenancy import tenant_rls_statements

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"
SWEEPER = "kb_articles_to_index(integer)"
CONTENT_CHANGED = (
    "OLD.title IS DISTINCT FROM NEW.title "
    "OR OLD.body_markdown IS DISTINCT FROM NEW.body_markdown "
    "OR OLD.category_id IS DISTINCT FROM NEW.category_id "
    "OR OLD.status IS DISTINCT FROM NEW.status"
)


def upgrade() -> None:
    op.execute("DROP TRIGGER bump_version ON knowledge_articles")
    op.execute(
        "CREATE TRIGGER bump_version BEFORE UPDATE ON knowledge_articles FOR EACH ROW "
        f"WHEN ({CONTENT_CHANGED}) EXECUTE FUNCTION bump_ticket_version()"
    )
    op.execute(
        """
        CREATE TABLE knowledge_chunks (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            article_id uuid NOT NULL,
            article_version integer NOT NULL,
            chunk_index integer NOT NULL,
            heading_path text NOT NULL,
            content text NOT NULL,
            token_count integer NOT NULL,
            embedding vector(384) NOT NULL,
            model_id uuid NOT NULL,
            content_tsv tsvector GENERATED ALWAYS AS (
                to_tsvector('english'::regconfig, heading_path || ' ' || content)
            ) STORED,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_knowledge_chunks PRIMARY KEY (id),
            CONSTRAINT fk_knowledge_chunks_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_knowledge_chunks_organization_id_article_id_knowledge_articles
                FOREIGN KEY (organization_id, article_id)
                REFERENCES knowledge_articles (organization_id, id),
            CONSTRAINT fk_knowledge_chunks_model_id_ml_models
                FOREIGN KEY (model_id) REFERENCES ml_models (id),
            CONSTRAINT uq_knowledge_chunks_article_id_article_version_chunk_index
                UNIQUE (article_id, article_version, chunk_index),
            CONSTRAINT ck_knowledge_chunks_chunk_index_nonnegative CHECK (chunk_index >= 0),
            CONSTRAINT ck_knowledge_chunks_token_count_positive CHECK (token_count > 0)
        );
        CREATE INDEX ix_knowledge_chunks_organization_id_article_id
            ON knowledge_chunks (organization_id, article_id);
        CREATE INDEX ix_knowledge_chunks_embedding_hnsw
            ON knowledge_chunks USING hnsw (embedding vector_cosine_ops);
        CREATE INDEX ix_knowledge_chunks_content_tsv
            ON knowledge_chunks USING gin (content_tsv);
        """
    )
    for statement in tenant_rls_statements("knowledge_chunks"):
        op.execute(statement)
    # The app keeps the default SELECT, INSERT, UPDATE and DELETE: chunks are derived data that
    # the indexing job replaces wholesale.

    op.execute(
        """
        CREATE FUNCTION kb_articles_to_index(p_limit integer)
        RETURNS TABLE (organization_id uuid, article_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            SELECT a.organization_id, a.id FROM knowledge_articles a
            WHERE (
                a.status = 'published'
                AND EXISTS (SELECT 1 FROM ml_models m WHERE m.task = 'embedding' AND m.is_active)
                AND NOT EXISTS (
                    SELECT 1 FROM knowledge_chunks c JOIN ml_models m ON m.id = c.model_id
                    WHERE c.article_id = a.id AND c.article_version = a.version AND m.is_active
                )
            ) OR (
                a.status <> 'published'
                AND EXISTS (SELECT 1 FROM knowledge_chunks c WHERE c.article_id = a.id)
            )
            ORDER BY a.updated_at DESC
            LIMIT least(greatest(p_limit, 0), 1000)
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SWEEPER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SWEEPER} TO {APP_ROLE}")
    # The function runs as the owner; these let the owner (only) read across organisations.
    for table in ("knowledge_articles", "knowledge_chunks"):
        op.execute(
            f"CREATE POLICY owner_index_lookup ON {table} FOR SELECT TO CURRENT_USER USING (true)"
        )


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {SWEEPER}")
    op.execute("DROP POLICY owner_index_lookup ON knowledge_articles")
    op.execute("DROP TABLE knowledge_chunks")
    op.execute("DROP TRIGGER bump_version ON knowledge_articles")
    op.execute(
        "CREATE TRIGGER bump_version BEFORE UPDATE ON knowledge_articles "
        "FOR EACH ROW EXECUTE FUNCTION bump_ticket_version()"
    )
