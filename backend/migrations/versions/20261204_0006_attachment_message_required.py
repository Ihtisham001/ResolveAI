"""Every attachment belongs to a message (P3-T5, D-P3T5-1).

Files arrive only with a ticket's first message, a reply or an internal note, and who may
download one follows that message's visibility. A file without a message would have no
visibility, so ``attachments.message_id`` becomes NOT NULL. Nothing wrote attachments before
P3-T5; the upgrade still refuses to run (rather than delete anything) if a row has no message.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Fails with a not-null violation if an attachment without a message exists.
    op.execute("ALTER TABLE attachments ALTER COLUMN message_id SET NOT NULL")


def downgrade() -> None:
    op.execute("ALTER TABLE attachments ALTER COLUMN message_id DROP NOT NULL")
