"""Knowledge base articles: ``knowledge_articles`` (P7-T1, FR-6.1, DATABASE_DESIGN §3.4).

* One row per article: Markdown body, optional ticket category, ``draft`` → ``published`` →
  ``archived`` (an archived article can be published again; nothing is deleted: "delete" archives).
* ``version`` for optimistic locking (If-Match), bumped by the existing ``bump_ticket_version()``
  trigger function on every UPDATE, as for tickets.
* ``index_status`` tracks search indexing (P7-T2 fills it in): ``not_indexed`` until then.
* Organisation-owned: forced RLS, composite foreign keys to the same organisation's category and
  users. The app role inserts and updates, never deletes.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

from app.core.tenancy import tenant_rls_statements

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE knowledge_articles (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            title text NOT NULL,
            body_markdown text NOT NULL,
            category_id uuid,
            status text DEFAULT 'draft' NOT NULL,
            version integer DEFAULT 1 NOT NULL,
            index_status text DEFAULT 'not_indexed' NOT NULL,
            author_id uuid NOT NULL,
            updated_by uuid NOT NULL,
            published_at timestamptz,
            archived_at timestamptz,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_knowledge_articles PRIMARY KEY (id),
            CONSTRAINT uq_knowledge_articles_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT fk_knowledge_articles_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_knowledge_articles_organization_id_category_id_ticket_categories
                FOREIGN KEY (organization_id, category_id)
                REFERENCES ticket_categories (organization_id, id),
            CONSTRAINT fk_knowledge_articles_organization_id_author_id_users
                FOREIGN KEY (organization_id, author_id) REFERENCES users (organization_id, id),
            CONSTRAINT fk_knowledge_articles_organization_id_updated_by_users
                FOREIGN KEY (organization_id, updated_by) REFERENCES users (organization_id, id),
            CONSTRAINT ck_knowledge_articles_title_length
                CHECK (char_length(btrim(title)) BETWEEN 1 AND 200),
            CONSTRAINT ck_knowledge_articles_body_length
                CHECK (char_length(body_markdown) <= 100000),
            CONSTRAINT ck_knowledge_articles_status_valid
                CHECK (status IN ('draft', 'published', 'archived')),
            CONSTRAINT ck_knowledge_articles_index_status_valid
                CHECK (index_status IN ('not_indexed', 'queued', 'indexed', 'failed')),
            CONSTRAINT ck_knowledge_articles_published_at
                CHECK (status <> 'published' OR published_at IS NOT NULL),
            CONSTRAINT ck_knowledge_articles_version_positive CHECK (version >= 1)
        );
        CREATE INDEX ix_knowledge_articles_organization_id_status
            ON knowledge_articles (organization_id, status);
        CREATE TRIGGER set_updated_at BEFORE UPDATE ON knowledge_articles
            FOR EACH ROW EXECUTE FUNCTION set_updated_at();
        CREATE TRIGGER bump_version BEFORE UPDATE ON knowledge_articles
            FOR EACH ROW EXECUTE FUNCTION bump_ticket_version();
        """
    )
    for statement in tenant_rls_statements("knowledge_articles"):
        op.execute(statement)
    # Default privileges (DB init script) grant the app SELECT, INSERT, UPDATE, DELETE.
    op.execute(f"REVOKE DELETE ON knowledge_articles FROM {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP TABLE knowledge_articles")
