"""Finished tickets run no SLA clock.

A resolved ticket whose first response was never sent kept that target pending: it sorted first
under "SLA due soonest", appeared in the breaching view and was alerted by the sweep, although
its badge (and the product) treat a resolved or closed ticket's targets as settled. Now:

* ``tickets.sla_next_due_at`` is NULL for resolved and closed tickets (it was NULL for closed
  only). A reopened ticket is active again, so its unmet targets count again.
* ``sla_attention_tickets`` skips resolved tickets as it already skipped closed ones.

PostgreSQL 17 ``SET EXPRESSION`` rewrites the stored column in place; the index stays.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-12
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEXT_DUE = """
    CASE WHEN status IN ({finished}) THEN NULL ELSE LEAST(
        CASE WHEN first_response_at IS NULL THEN first_response_due_at END,
        CASE WHEN first_resolved_at IS NULL THEN resolution_due_at END
    ) END
"""


def _next_due(finished: str) -> str:
    return (
        "ALTER TABLE tickets ALTER COLUMN sla_next_due_at SET EXPRESSION AS ("
        + NEXT_DUE.format(finished=finished)
        + ")"
    )


def upgrade() -> None:
    op.execute(_next_due("'resolved', 'closed'"))
    op.execute(
        """
        CREATE OR REPLACE FUNCTION sla_attention_tickets(p_now timestamptz, p_limit integer)
        RETURNS TABLE (organization_id uuid, ticket_id uuid, kind text, target text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            WITH targets AS (
                SELECT t.organization_id, t.id, 'first_response'::text AS target,
                       t.created_at, t.first_response_due_at AS due
                FROM tickets t
                WHERE t.first_response_due_at IS NOT NULL AND t.first_response_at IS NULL
                  AND t.status NOT IN ('resolved', 'closed')
                UNION ALL
                SELECT t.organization_id, t.id, 'resolution'::text,
                       t.created_at, t.resolution_due_at
                FROM tickets t
                WHERE t.resolution_due_at IS NOT NULL AND t.first_resolved_at IS NULL
                  AND t.status NOT IN ('resolved', 'closed')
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


def downgrade() -> None:
    op.execute(_next_due("'closed'"))
    op.execute(
        """
        CREATE OR REPLACE FUNCTION sla_attention_tickets(p_now timestamptz, p_limit integer)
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
