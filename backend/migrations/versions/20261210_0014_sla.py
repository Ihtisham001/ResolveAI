"""SLA policies and ticket due times (P9-T1, P9-T2; FR-8.1 to FR-8.3; DATABASE_DESIGN §3.4).

* ``sla_policies``: first-response and resolution targets per priority, optionally per category.
  One active policy per (priority, category or none). Forced RLS; never deleted (deactivated).
* ``tickets``: ``sla_policy_id``, ``first_response_due_at``, ``resolution_due_at`` (set by the
  ticket service on creation and on priority or category changes) and the stored generated
  ``sla_next_due_at``: the earliest target not met yet (NULL when none, or closed), for the
  "sort by SLA due" order and the at-risk / breaching views.
* **No breach flags on tickets** (D-P9T1-1, deviating from DATABASE_DESIGN's
  ``sla_*_breached``): an UPDATE bumps the ticket's ``version`` and ``updated_at`` (triggers), so a
  sweep writing flags would give agents false 409s and reorder lists. The state (on track, at
  risk, breached, met) is computed from the due times; the sweep records ``sla_at_risk`` and
  ``sla_breached`` ticket events and notifications instead.
* ``sla_attention_tickets``: SECURITY DEFINER lookup for the sweep (identifiers only, like
  ``ai_unanalysed_tickets``); the owner gets SELECT-only lookup policies on the tables it reads.
  An alert is recorded once per (target, due time): a recomputed due time can alert again.
* Notification types ``sla_at_risk`` and ``sla_breached``.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

from app.core.tenancy import tenant_rls_statements

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"
SWEEPER = "sla_attention_tickets(timestamptz, integer)"
OLD_TYPES = "'ticket_assigned', 'customer_replied', 'ticket_escalated'"
NEW_TYPES = f"{OLD_TYPES}, 'sla_at_risk', 'sla_breached'"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE sla_policies (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            name text NOT NULL,
            priority text NOT NULL,
            category_id uuid,
            first_response_minutes integer NOT NULL,
            resolution_minutes integer NOT NULL,
            is_active boolean DEFAULT true NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_sla_policies PRIMARY KEY (id),
            CONSTRAINT uq_sla_policies_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT fk_sla_policies_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_sla_policies_organization_id_category_id_ticket_categories
                FOREIGN KEY (organization_id, category_id)
                REFERENCES ticket_categories (organization_id, id),
            CONSTRAINT ck_sla_policies_name_length
                CHECK (char_length(btrim(name)) BETWEEN 1 AND 100),
            CONSTRAINT ck_sla_policies_priority_valid
                CHECK (priority IN ('low', 'medium', 'high', 'critical')),
            CONSTRAINT ck_sla_policies_first_response_positive
                CHECK (first_response_minutes > 0 AND first_response_minutes <= 525600),
            CONSTRAINT ck_sla_policies_resolution_after_first_response
                CHECK (resolution_minutes > first_response_minutes
                       AND resolution_minutes <= 525600)
        );
        CREATE UNIQUE INDEX uq_sla_policies_active_target ON sla_policies (
            organization_id, priority,
            COALESCE(category_id, '00000000-0000-0000-0000-000000000000'::uuid)
        ) WHERE is_active;
        CREATE TRIGGER set_updated_at BEFORE UPDATE ON sla_policies
            FOR EACH ROW EXECUTE FUNCTION set_updated_at();

        ALTER TABLE tickets
            ADD COLUMN sla_policy_id uuid,
            ADD COLUMN first_response_due_at timestamptz,
            ADD COLUMN resolution_due_at timestamptz,
            ADD CONSTRAINT fk_tickets_organization_id_sla_policy_id_sla_policies
                FOREIGN KEY (organization_id, sla_policy_id)
                REFERENCES sla_policies (organization_id, id),
            ADD CONSTRAINT ck_tickets_sla_due_times_together CHECK (
                (sla_policy_id IS NULL) = (first_response_due_at IS NULL)
                AND (sla_policy_id IS NULL) = (resolution_due_at IS NULL)
            );
        ALTER TABLE tickets ADD COLUMN sla_next_due_at timestamptz GENERATED ALWAYS AS (
            CASE WHEN status = 'closed' THEN NULL ELSE LEAST(
                CASE WHEN first_response_at IS NULL THEN first_response_due_at END,
                CASE WHEN first_resolved_at IS NULL THEN resolution_due_at END
            ) END
        ) STORED;
        CREATE INDEX ix_tickets_organization_id_sla_next_due_at
            ON tickets (organization_id, sla_next_due_at, id);
        """
    )
    for statement in tenant_rls_statements("sla_policies"):
        op.execute(statement)
    op.execute(f"REVOKE DELETE ON sla_policies FROM {APP_ROLE}")

    op.execute("ALTER TABLE notifications DROP CONSTRAINT ck_notifications_type_valid")
    op.execute(
        "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_type_valid "
        f"CHECK (type IN ({NEW_TYPES}))"
    )

    # Targets not met yet that have reached 80 % of their time (at risk) or their due time
    # (breached), and whose matching event has not been recorded. Identifiers only.
    op.execute(
        """
        CREATE FUNCTION sla_attention_tickets(p_now timestamptz, p_limit integer)
        RETURNS TABLE (organization_id uuid, ticket_id uuid, kind text, target text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            WITH targets AS (
                SELECT t.organization_id, t.id, 'first_response'::text AS target,
                       t.created_at, t.first_response_due_at AS due
                FROM tickets t
                WHERE t.first_response_due_at IS NOT NULL AND t.first_response_at IS NULL
                  AND t.status <> 'closed'
                UNION ALL
                SELECT t.organization_id, t.id, 'resolution'::text,
                       t.created_at, t.resolution_due_at
                FROM tickets t
                WHERE t.resolution_due_at IS NOT NULL AND t.first_resolved_at IS NULL
                  AND t.status <> 'closed'
            ), due AS (
                SELECT organization_id, id, target, due,
                       CASE WHEN p_now >= due THEN 'breached' ELSE 'at_risk' END AS kind
                FROM targets
                WHERE p_now >= created_at + (due - created_at) * 0.8
            )
            SELECT d.organization_id, d.id, d.kind, d.target FROM due d
            WHERE NOT EXISTS (
                SELECT 1 FROM ticket_events e
                WHERE e.ticket_id = d.id AND e.event_type = 'sla_' || d.kind
                  AND e.metadata ->> 'target' = d.target
                  AND (e.metadata ->> 'due_at')::timestamptz = d.due
            )
            ORDER BY d.due
            LIMIT least(greatest(p_limit, 0), 1000)
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SWEEPER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SWEEPER} TO {APP_ROLE}")
    # tickets already has owner_sweeper_lookup (0008); the sweep also reads ticket_events.
    op.execute(
        "CREATE POLICY owner_sweeper_lookup ON ticket_events FOR SELECT TO CURRENT_USER "
        "USING (true)"
    )


def downgrade() -> None:
    op.execute("DROP POLICY owner_sweeper_lookup ON ticket_events")
    op.execute(f"DROP FUNCTION {SWEEPER}")
    # Forced RLS hides every organisation's rows from the owner too: a temporary owner-only
    # policy lets this one delete reach them (RLS itself stays forced).
    op.execute(
        "CREATE POLICY owner_downgrade_cleanup ON notifications FOR ALL TO CURRENT_USER "
        "USING (true)"
    )
    op.execute("DELETE FROM notifications WHERE type IN ('sla_at_risk', 'sla_breached')")
    op.execute("DROP POLICY owner_downgrade_cleanup ON notifications")
    op.execute("ALTER TABLE notifications DROP CONSTRAINT ck_notifications_type_valid")
    op.execute(
        "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_type_valid "
        f"CHECK (type IN ({OLD_TYPES}))"
    )
    op.execute(
        """
        DROP INDEX ix_tickets_organization_id_sla_next_due_at;
        ALTER TABLE tickets
            DROP COLUMN sla_next_due_at,
            DROP CONSTRAINT ck_tickets_sla_due_times_together,
            DROP CONSTRAINT fk_tickets_organization_id_sla_policy_id_sla_policies,
            DROP COLUMN resolution_due_at,
            DROP COLUMN first_response_due_at,
            DROP COLUMN sla_policy_id;
        DROP TABLE sla_policies;
        """
    )
