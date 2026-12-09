"""Reply suggestions: ``ai_response_suggestions`` (P7-T5, FR-6.4 to FR-6.7, DATABASE_DESIGN §3.4).

The audit of every reply draft the assistant made: who asked, for which ticket, what was retrieved
(chunk ids and scores, never the text), the model and prompt version, the outcome (``answered``,
``insufficient_context``, ``llm_unavailable``), the draft, the validation flags and the time it
took. ``status`` records what the agent did with it (``generated`` → ``used`` with the message that
was sent, or ``discarded``), so draft, edits (draft vs sent message) and sent version can be
compared (FR-6.6). Organisation-owned: forced RLS, composite foreign keys; the app inserts and
records the decision, never deletes.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

from app.core.tenancy import tenant_rls_statements

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ai_response_suggestions (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            ticket_id uuid NOT NULL,
            requested_by uuid NOT NULL,
            query_text text NOT NULL,
            retrieved jsonb DEFAULT '[]'::jsonb NOT NULL,
            outcome text NOT NULL,
            draft text,
            validation jsonb DEFAULT '{}'::jsonb NOT NULL,
            llm_model text NOT NULL,
            prompt_version text NOT NULL,
            status text DEFAULT 'generated' NOT NULL,
            sent_message_id uuid,
            decided_at timestamptz,
            latency_ms integer NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_ai_response_suggestions PRIMARY KEY (id),
            CONSTRAINT fk_ai_response_suggestions_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_ai_response_suggestions_organization_id_ticket_id_tickets
                FOREIGN KEY (organization_id, ticket_id) REFERENCES tickets (organization_id, id),
            CONSTRAINT fk_ai_response_suggestions_organization_id_requested_by_users
                FOREIGN KEY (organization_id, requested_by) REFERENCES users (organization_id, id),
            CONSTRAINT fk_ai_response_suggestions_organization_id_sent_message_id_ticket_messages
                FOREIGN KEY (organization_id, sent_message_id)
                REFERENCES ticket_messages (organization_id, id),
            CONSTRAINT ck_ai_response_suggestions_outcome_valid
                CHECK (outcome IN ('answered', 'insufficient_context', 'llm_unavailable')),
            CONSTRAINT ck_ai_response_suggestions_status_valid
                CHECK (status IN ('generated', 'used', 'discarded')),
            CONSTRAINT ck_ai_response_suggestions_used_has_message
                CHECK (status <> 'used' OR sent_message_id IS NOT NULL),
            CONSTRAINT ck_ai_response_suggestions_retrieved_is_array
                CHECK (jsonb_typeof(retrieved) = 'array'),
            CONSTRAINT ck_ai_response_suggestions_validation_is_object
                CHECK (jsonb_typeof(validation) = 'object'),
            CONSTRAINT ck_ai_response_suggestions_query_length
                CHECK (char_length(query_text) <= 2000),
            CONSTRAINT ck_ai_response_suggestions_latency_nonnegative CHECK (latency_ms >= 0)
        );
        CREATE INDEX ix_ai_response_suggestions_organization_id_ticket_id
            ON ai_response_suggestions (organization_id, ticket_id, created_at);
        CREATE TRIGGER set_updated_at BEFORE UPDATE ON ai_response_suggestions
            FOR EACH ROW EXECUTE FUNCTION set_updated_at();
        """
    )
    for statement in tenant_rls_statements("ai_response_suggestions"):
        op.execute(statement)
    op.execute(f"REVOKE DELETE ON ai_response_suggestions FROM {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP TABLE ai_response_suggestions")
