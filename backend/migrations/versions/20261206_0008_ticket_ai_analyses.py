"""Ticket analyses: ``ticket_ai_analyses`` and the sweeper lookup (P5-T8, DATABASE_DESIGN §3.3).

* ``ticket_ai_analyses``: one row per analysis run of a ticket (re-runs keep history), with the
  ``ml_models`` rows that produced it. Organisation-owned (RLS) and append-only for the app role:
  a stored analysis is never changed (no UPDATE or DELETE privilege).
* **No ``tickets.ai_status`` column** (D-P5T8-1). A ticket is waiting for analysis while it has no
  analysis row; the latest row says whether it succeeded. Updating a status column on ``tickets``
  would bump the ticket's ``version`` and ``updated_at`` (triggers), so an agent editing the
  ticket while the worker finished would get a false 409, and lists would reorder.
* ``ai_unanalysed_tickets``: SECURITY DEFINER lookup for the worker's sweeper, which re-enqueues
  tickets whose enqueue was lost (Redis or the worker down). It returns only (organisation id,
  ticket id) pairs of recent tickets with no analysis; the job then binds that organisation and
  reads the ticket under RLS, like the pre-auth resolvers. Only the owner (which runs the
  function) gets the matching cross-organisation SELECT policies.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

from app.core.tenancy import tenant_rls_statements

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"
SWEEPER = "ai_unanalysed_tickets(timestamptz, timestamptz, integer)"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ticket_ai_analyses (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            ticket_id uuid NOT NULL,
            reason text NOT NULL,
            status text NOT NULL,
            category_label text,
            category_confidence double precision,
            category_top_k jsonb,
            needs_review boolean,
            review_threshold double precision,
            classifier_model_id uuid,
            sentiment_label text,
            sentiment_score double precision,
            sentiment_confidence double precision,
            sentiment_model_id uuid,
            error text,
            latency_ms integer NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_ticket_ai_analyses PRIMARY KEY (id),
            CONSTRAINT uq_ticket_ai_analyses_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT fk_ticket_ai_analyses_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_ticket_ai_analyses_organization_id_ticket_id_tickets
                FOREIGN KEY (organization_id, ticket_id) REFERENCES tickets (organization_id, id),
            CONSTRAINT fk_ticket_ai_analyses_classifier_model_id_ml_models
                FOREIGN KEY (classifier_model_id) REFERENCES ml_models (id),
            CONSTRAINT fk_ticket_ai_analyses_sentiment_model_id_ml_models
                FOREIGN KEY (sentiment_model_id) REFERENCES ml_models (id),
            CONSTRAINT ck_ticket_ai_analyses_reason_valid
                CHECK (reason IN ('created', 'sweep', 'manual')),
            CONSTRAINT ck_ticket_ai_analyses_status_valid
                CHECK (status IN ('success', 'partial', 'failed')),
            CONSTRAINT ck_ticket_ai_analyses_category_complete CHECK (
                (category_label IS NULL) = (category_confidence IS NULL)
                AND (category_label IS NULL) = (category_top_k IS NULL)
                AND (category_label IS NULL) = (needs_review IS NULL)
                AND (category_label IS NULL OR classifier_model_id IS NOT NULL)
            ),
            CONSTRAINT ck_ticket_ai_analyses_category_confidence_range
                CHECK (category_confidence BETWEEN 0 AND 1),
            CONSTRAINT ck_ticket_ai_analyses_category_top_k_is_array
                CHECK (jsonb_typeof(category_top_k) = 'array'),
            CONSTRAINT ck_ticket_ai_analyses_review_threshold_range
                CHECK (review_threshold BETWEEN 0 AND 1),
            CONSTRAINT ck_ticket_ai_analyses_sentiment_complete CHECK (
                (sentiment_label IS NULL) = (sentiment_score IS NULL)
                AND (sentiment_label IS NULL) = (sentiment_confidence IS NULL)
                AND (sentiment_label IS NULL OR sentiment_model_id IS NOT NULL)
            ),
            CONSTRAINT ck_ticket_ai_analyses_sentiment_label_valid
                CHECK (sentiment_label IN ('negative', 'neutral', 'positive')),
            CONSTRAINT ck_ticket_ai_analyses_sentiment_score_range
                CHECK (sentiment_score BETWEEN -1 AND 1),
            CONSTRAINT ck_ticket_ai_analyses_sentiment_confidence_range
                CHECK (sentiment_confidence BETWEEN 0 AND 1),
            CONSTRAINT ck_ticket_ai_analyses_status_matches_results CHECK (
                CASE status
                    WHEN 'success' THEN category_label IS NOT NULL
                        AND sentiment_label IS NOT NULL AND error IS NULL
                    WHEN 'failed' THEN category_label IS NULL
                        AND sentiment_label IS NULL AND error IS NOT NULL
                    ELSE category_label IS NULL OR sentiment_label IS NULL
                END
            ),
            CONSTRAINT ck_ticket_ai_analyses_error_length
                CHECK (char_length(error) BETWEEN 1 AND 500),
            CONSTRAINT ck_ticket_ai_analyses_latency_not_negative CHECK (latency_ms >= 0)
        );
        CREATE INDEX ix_ticket_ai_analyses_ticket_id_created_at
            ON ticket_ai_analyses (ticket_id, created_at DESC);
        """
    )
    for statement in tenant_rls_statements("ticket_ai_analyses"):
        op.execute(statement)
    # Default privileges (DB init script) grant the app SELECT, INSERT, UPDATE, DELETE.
    op.execute(f"REVOKE UPDATE, DELETE ON ticket_ai_analyses FROM {APP_ROLE}")

    # ------------------------------------------------------------------ sweeper lookup
    op.execute(
        """
        CREATE FUNCTION ai_unanalysed_tickets(
            p_created_before timestamptz, p_created_after timestamptz, p_limit integer
        )
        RETURNS TABLE (organization_id uuid, ticket_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            SELECT t.organization_id, t.id FROM tickets t
            WHERE t.created_at < p_created_before AND t.created_at >= p_created_after
              AND NOT EXISTS (SELECT 1 FROM ticket_ai_analyses a WHERE a.ticket_id = t.id)
            ORDER BY t.created_at
            LIMIT least(greatest(p_limit, 0), 1000)
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SWEEPER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SWEEPER} TO {APP_ROLE}")
    # The function runs as the owner; these let the owner (only) read across organisations.
    for table in ("tickets", "ticket_ai_analyses"):
        op.execute(
            f"CREATE POLICY owner_sweeper_lookup ON {table} FOR SELECT TO CURRENT_USER USING (true)"
        )


def downgrade() -> None:
    op.execute("DROP POLICY owner_sweeper_lookup ON tickets")
    op.execute(f"DROP FUNCTION {SWEEPER}")
    op.execute("DROP TABLE ticket_ai_analyses")
