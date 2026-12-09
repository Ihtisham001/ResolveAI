"""Agent profiles and skills for auto-assignment and workload (P9-T3; FR-8.4, FR-8.5).

* ``agent_profiles``: one row per staff member who has assignment settings: ``max_open_tickets``
  (capacity, 1 to 500) and ``is_available``. Staff without a row use the defaults in
  ``app.modules.assignment.rules`` (agents available, admins not; capacity 10). Never deleted.
* ``agent_skills``: the categories a staff member handles, with ``proficiency`` 1 to 5. The app
  replaces a person's set, so it may delete these rows.

Both are organisation-owned with forced RLS and composite foreign keys. The organisation setting
``auto_assign_enabled`` lives in ``organizations.settings`` (no migration).

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

from app.core.tenancy import tenant_rls_statements

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE agent_profiles (
            user_id uuid NOT NULL,
            organization_id uuid NOT NULL,
            max_open_tickets integer DEFAULT 10 NOT NULL,
            is_available boolean DEFAULT true NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_agent_profiles PRIMARY KEY (user_id),
            CONSTRAINT fk_agent_profiles_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_agent_profiles_organization_id_user_id_users
                FOREIGN KEY (organization_id, user_id) REFERENCES users (organization_id, id),
            CONSTRAINT ck_agent_profiles_capacity_range
                CHECK (max_open_tickets BETWEEN 1 AND 500)
        );
        CREATE TRIGGER set_updated_at BEFORE UPDATE ON agent_profiles
            FOR EACH ROW EXECUTE FUNCTION set_updated_at();

        CREATE TABLE agent_skills (
            user_id uuid NOT NULL,
            category_id uuid NOT NULL,
            organization_id uuid NOT NULL,
            proficiency smallint DEFAULT 3 NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_agent_skills PRIMARY KEY (user_id, category_id),
            CONSTRAINT fk_agent_skills_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_agent_skills_organization_id_user_id_users
                FOREIGN KEY (organization_id, user_id) REFERENCES users (organization_id, id),
            CONSTRAINT fk_agent_skills_organization_id_category_id_ticket_categories
                FOREIGN KEY (organization_id, category_id)
                REFERENCES ticket_categories (organization_id, id),
            CONSTRAINT ck_agent_skills_proficiency_range CHECK (proficiency BETWEEN 1 AND 5)
        );
        CREATE INDEX ix_agent_skills_organization_id_category_id
            ON agent_skills (organization_id, category_id);
        """
    )
    for table in ("agent_profiles", "agent_skills"):
        for statement in tenant_rls_statements(table):
            op.execute(statement)
    op.execute(f"REVOKE DELETE ON agent_profiles FROM {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP TABLE agent_skills")
    op.execute("DROP TABLE agent_profiles")
