"""Baseline: no tables yet; restrict write access to the migration history.

The first real tables arrive in P2-T1. This revision gives Alembic a known starting point and
hardens ``alembic_version``. That table is created by the owner role, so the default privileges
from the DB init script grant the runtime app role INSERT/UPDATE/DELETE on it. Those grants are
revoked here: only the owner (migrations) may change which schema version the database claims to
be at. Other roles keep SELECT (read-only, e.g. for future version checks).

Revision ID: 0001
Revises:
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE grantee_name text;
        BEGIN
            FOR grantee_name IN
                SELECT DISTINCT grantee FROM information_schema.role_table_grants
                WHERE table_schema = current_schema()
                  AND table_name = 'alembic_version'
                  AND grantee NOT IN (current_user, 'PUBLIC')
                  AND privilege_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')
            LOOP
                EXECUTE format(
                    'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLE alembic_version FROM %I',
                    grantee_name
                );
            END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    # Nothing to undo: the revoked grants were not created by this migration.
    pass
