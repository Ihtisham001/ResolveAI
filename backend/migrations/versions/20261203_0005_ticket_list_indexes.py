"""Indexes for ticket lists sorted by last update (P3-T4, D-P3T4-6).

``sort=updated_at`` / ``-updated_at`` order by ``(updated_at, id)`` and page with a row
comparison on the same pair, for the organisation (staff) and for one customer (portal). Both
directions use the same index (scanned backwards for ascending order).

Creation order is the primary key (UUIDv7). No priority index, and search runs as a filter
under RLS (its operators are not LEAKPROOF, so the GIN indexes of migration 0003 are not used):
see the query-plan measurements in docs/DATABASE_DESIGN.md §3.2.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_tickets_organization_id_updated_at "
        "ON tickets (organization_id, updated_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_tickets_organization_id_customer_id_updated_at "
        "ON tickets (organization_id, customer_id, updated_at DESC, id DESC)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_tickets_organization_id_customer_id_updated_at")
    op.execute("DROP INDEX ix_tickets_organization_id_updated_at")
