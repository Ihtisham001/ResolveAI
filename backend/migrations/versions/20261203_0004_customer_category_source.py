"""Customers may choose a ticket's category: ``tickets.category_source`` accepts ``customer``.

P3-T3 (D-P3T3-2). The portal's create form offers the organisation's active categories; the
source records who chose the category, so later phases can tell customer choices from AI
predictions and agent corrections.

Downgrade: ``customer`` is not a valid source before this revision, so those rows are recorded
as ``agent`` (the closest earlier meaning: a person chose the category). Each organisation's
rows are changed under its own organisation context, so RLS applies as usual.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT = "ck_tickets_category_source_valid"


def _replace_check(sources: tuple[str, ...]) -> None:
    allowed = ", ".join(f"'{source}'" for source in sources)
    op.execute(f"ALTER TABLE tickets DROP CONSTRAINT {CONSTRAINT}")
    op.execute(
        f"ALTER TABLE tickets ADD CONSTRAINT {CONSTRAINT} "
        f"CHECK (category_source IS NULL OR category_source IN ({allowed}))"
    )


def upgrade() -> None:
    _replace_check(("ai", "agent", "import", "customer"))


def downgrade() -> None:
    if not context.is_offline_mode():
        bind = op.get_bind()
        organisations = bind.execute(sa.text("SELECT id FROM organizations")).scalars().all()
        for org_id in organisations:
            bind.execute(
                sa.text("SELECT set_config('app.org_id', :org, true)"), {"org": str(org_id)}
            )
            bind.execute(
                sa.text(
                    "UPDATE tickets SET category_source = 'agent' "
                    "WHERE category_source = 'customer'"
                )
            )
        bind.execute(sa.text("SELECT set_config('app.org_id', '', true)"))
    _replace_check(("ai", "agent", "import"))
