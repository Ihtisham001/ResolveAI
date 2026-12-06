"""Ticket links: ``ticket_links`` (P6-T3, FR-5.4, DATABASE_DESIGN §3.3).

* ``ticket_links``: an agent's decision about two tickets of one organisation, either a confirmed
  link (``duplicate`` or ``related``) or a rejected duplicate suggestion. "Possible duplicate"
  suggestions themselves are not stored: they are computed when the similar tickets are read, at
  the organisation's current threshold (D-P6T3-1), so only decisions are rows here.
* One row per unordered pair and link type (unique index on ``least``/``greatest`` of the ids).
  A decision can change (confirmed, then unlinked = rejected); a row is never deleted, and
  linking never closes, merges or deletes either ticket.
* Organisation-owned (RLS, composite foreign keys to the same organisation's tickets and user).
  The app role inserts and updates, never deletes.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

from app.core.tenancy import tenant_rls_statements

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ticket_links (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            source_ticket_id uuid NOT NULL,
            target_ticket_id uuid NOT NULL,
            link_type text NOT NULL,
            status text NOT NULL,
            origin text NOT NULL,
            similarity real,
            decided_by uuid NOT NULL,
            decided_at timestamptz NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_ticket_links PRIMARY KEY (id),
            CONSTRAINT fk_ticket_links_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_ticket_links_organization_id_source_ticket_id_tickets
                FOREIGN KEY (organization_id, source_ticket_id)
                REFERENCES tickets (organization_id, id),
            CONSTRAINT fk_ticket_links_organization_id_target_ticket_id_tickets
                FOREIGN KEY (organization_id, target_ticket_id)
                REFERENCES tickets (organization_id, id),
            CONSTRAINT fk_ticket_links_organization_id_decided_by_users
                FOREIGN KEY (organization_id, decided_by) REFERENCES users (organization_id, id),
            CONSTRAINT ck_ticket_links_not_self CHECK (source_ticket_id <> target_ticket_id),
            CONSTRAINT ck_ticket_links_link_type_valid
                CHECK (link_type IN ('duplicate', 'related')),
            CONSTRAINT ck_ticket_links_status_valid CHECK (status IN ('confirmed', 'rejected')),
            CONSTRAINT ck_ticket_links_origin_valid CHECK (origin IN ('suggestion', 'manual')),
            CONSTRAINT ck_ticket_links_similarity_range
                CHECK (similarity IS NULL OR (similarity >= -1 AND similarity <= 1))
        );
        CREATE UNIQUE INDEX uq_ticket_links_pair ON ticket_links (
            organization_id,
            least(source_ticket_id, target_ticket_id),
            greatest(source_ticket_id, target_ticket_id),
            link_type
        );
        CREATE INDEX ix_ticket_links_organization_id_source_ticket_id
            ON ticket_links (organization_id, source_ticket_id);
        CREATE INDEX ix_ticket_links_organization_id_target_ticket_id
            ON ticket_links (organization_id, target_ticket_id);
        CREATE TRIGGER set_updated_at BEFORE UPDATE ON ticket_links
            FOR EACH ROW EXECUTE FUNCTION set_updated_at();
        """
    )
    for statement in tenant_rls_statements("ticket_links"):
        op.execute(statement)
    # Default privileges (DB init script) grant the app SELECT, INSERT, UPDATE, DELETE.
    op.execute(f"REVOKE DELETE ON ticket_links FROM {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP TABLE ticket_links")
