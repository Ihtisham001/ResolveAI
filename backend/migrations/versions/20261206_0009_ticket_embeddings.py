"""Ticket embeddings: ``ticket_embeddings`` and the sweeper lookup (P6-T1, DATABASE_DESIGN §3.3).

* ``ticket_embeddings``: one 384-dimensional vector per ticket (subject and description, which
  never change after creation), with the ``ml_models`` row that produced it. Organisation-owned
  (RLS). The app role inserts and, when the active embedder changes, updates a row; it never
  deletes one.
* HNSW index with ``vector_cosine_ops`` (pgvector 0.8). Similarity queries (P6-T3) always filter
  on ``organization_id`` and use ``hnsw.iterative_scan`` so the filter does not starve results
  (risk R-07).
* ``ai_unembedded_tickets``: SECURITY DEFINER lookup for the worker's sweeper. It returns only
  (organisation id, ticket id) pairs of settled tickets with no embedding from the active
  embedding model, newest first: lost enqueues, tickets older than the embedder (backfill) and a
  newly activated model are all handled the same way. The job then binds that organisation and
  reads the ticket under RLS. Only the owner (which runs the function) gets the matching
  cross-organisation SELECT policy; the one on ``tickets`` exists since migration 0008.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

from app.core.tenancy import tenant_rls_statements

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"
SWEEPER = "ai_unembedded_tickets(timestamptz, integer)"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ticket_embeddings (
            ticket_id uuid NOT NULL,
            organization_id uuid NOT NULL,
            model_id uuid NOT NULL,
            embedding vector(384) NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_ticket_embeddings PRIMARY KEY (ticket_id),
            CONSTRAINT fk_ticket_embeddings_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_ticket_embeddings_organization_id_ticket_id_tickets
                FOREIGN KEY (organization_id, ticket_id) REFERENCES tickets (organization_id, id),
            CONSTRAINT fk_ticket_embeddings_model_id_ml_models
                FOREIGN KEY (model_id) REFERENCES ml_models (id)
        );
        CREATE INDEX ix_ticket_embeddings_organization_id ON ticket_embeddings (organization_id);
        CREATE INDEX ix_ticket_embeddings_embedding_hnsw
            ON ticket_embeddings USING hnsw (embedding vector_cosine_ops);
        CREATE TRIGGER set_updated_at BEFORE UPDATE ON ticket_embeddings
            FOR EACH ROW EXECUTE FUNCTION set_updated_at();
        """
    )
    for statement in tenant_rls_statements("ticket_embeddings"):
        op.execute(statement)
    # Default privileges (DB init script) grant the app SELECT, INSERT, UPDATE, DELETE.
    op.execute(f"REVOKE DELETE ON ticket_embeddings FROM {APP_ROLE}")

    # ------------------------------------------------------------------ sweeper lookup
    op.execute(
        """
        CREATE FUNCTION ai_unembedded_tickets(p_created_before timestamptz, p_limit integer)
        RETURNS TABLE (organization_id uuid, ticket_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            SELECT t.organization_id, t.id FROM tickets t
            WHERE t.created_at < p_created_before
              AND EXISTS (SELECT 1 FROM ml_models m WHERE m.task = 'embedding' AND m.is_active)
              AND NOT EXISTS (
                  SELECT 1 FROM ticket_embeddings e JOIN ml_models m ON m.id = e.model_id
                  WHERE e.ticket_id = t.id AND m.is_active
              )
            ORDER BY t.created_at DESC
            LIMIT least(greatest(p_limit, 0), 1000)
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SWEEPER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SWEEPER} TO {APP_ROLE}")
    # The function runs as the owner; this lets the owner (only) read across organisations.
    op.execute(
        "CREATE POLICY owner_sweeper_lookup ON ticket_embeddings "
        "FOR SELECT TO CURRENT_USER USING (true)"
    )


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {SWEEPER}")
    op.execute("DROP TABLE ticket_embeddings")
