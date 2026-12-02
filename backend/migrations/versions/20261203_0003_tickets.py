"""Tickets: categories, numbering, tickets, messages, attachments, events, feedback, notifications.

P3-T2 (docs/DATABASE_DESIGN.md §3.2, §3.5; decisions D-P3T2-1 to D-P3T2-5).

* **Row-Level Security** (ENABLE + FORCE, ``tenant_isolation``) on all eight tables.
* **Composite foreign keys** ``(organization_id, x_id)`` for every reference between rows, so a
  reference to another organisation's row is a constraint violation.
* **Least privilege for the app role** (D-P3T2-5): no DELETE on categories (deactivate with
  ``is_active``), sequences, tickets and feedback; messages and events are immutable (no UPDATE
  or DELETE). Events are also guarded by a trigger that rejects UPDATE, DELETE and TRUNCATE for
  every role, like the audit log.
* ``tickets.version`` (D-P3T2-2) is raised by a trigger on every UPDATE (optimistic locking).
* **Backfill**: organisations that exist before this migration get the 8 default categories and
  their ticket sequence (D-P3T2-4). New organisations get them from the signup service. The
  values are frozen here (a migration must not change when application code does).

Columns of later phases are added by those phases' migrations (D-P3T2-1).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-03
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

from app.core.ids import uuid7
from app.core.tenancy import tenant_rls_statements

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"

TABLES = (  # creation order; dropped in reverse
    "ticket_categories",
    "ticket_sequences",
    "tickets",
    "ticket_messages",
    "attachments",
    "ticket_events",
    "customer_feedback",
    "notifications",
)

# Frozen copy of app/modules/tickets/defaults.py at the time of this migration.
DEFAULT_CATEGORIES = (
    ("payment_issues", "Payment Issues"),
    ("delivery_issues", "Delivery Issues"),
    ("refund_requests", "Refund Requests"),
    ("account_access", "Account Access"),
    ("subscription_issues", "Subscription Issues"),
    ("general_enquiries", "General Enquiries"),
    ("technical_problems", "Technical Problems"),
    ("product_complaints", "Product Complaints"),
)


def _prefix(slug: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", slug.upper())[:10] or "TKT"


def upgrade() -> None:
    # ------------------------------------------------------------------ trigger functions
    op.execute(
        """
        CREATE FUNCTION bump_ticket_version() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            NEW.version := OLD.version + 1;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION reject_ticket_event_change() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            RAISE EXCEPTION 'ticket_events is append-only'
                USING ERRCODE = 'insufficient_privilege';
        END $$
        """
    )

    # ------------------------------------------------------------------------------ tables
    op.execute(
        r"""
        CREATE TABLE ticket_categories (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            key text NOT NULL,
            name text NOT NULL,
            ml_label text,
            is_active boolean DEFAULT true NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_ticket_categories PRIMARY KEY (id),
            CONSTRAINT uq_ticket_categories_organization_id_key UNIQUE (organization_id, key),
            CONSTRAINT uq_ticket_categories_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT fk_ticket_categories_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT ck_ticket_categories_key_format CHECK (key ~ '^[a-z][a-z0-9_]{1,49}$'),
            CONSTRAINT ck_ticket_categories_name_length
                CHECK (char_length(btrim(name)) BETWEEN 1 AND 100),
            CONSTRAINT ck_ticket_categories_ml_label_length
                CHECK (ml_label IS NULL OR char_length(ml_label) BETWEEN 1 AND 100)
        );

        CREATE TABLE ticket_sequences (
            organization_id uuid NOT NULL,
            prefix text NOT NULL,
            next_value bigint DEFAULT 1 NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_ticket_sequences PRIMARY KEY (organization_id),
            CONSTRAINT fk_ticket_sequences_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT ck_ticket_sequences_prefix_format CHECK (prefix ~ '^[A-Z0-9]{1,10}$'),
            CONSTRAINT ck_ticket_sequences_next_value_positive CHECK (next_value >= 1)
        );

        CREATE TABLE tickets (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            reference text NOT NULL,
            customer_id uuid NOT NULL,
            subject text NOT NULL,
            description text NOT NULL,
            status text DEFAULT 'open' NOT NULL,
            priority text DEFAULT 'medium' NOT NULL,
            priority_source text DEFAULT 'default' NOT NULL,
            category_id uuid,
            category_source text,
            assignee_id uuid,
            first_response_at timestamptz,
            first_resolved_at timestamptz,
            resolved_at timestamptz,
            closed_at timestamptz,
            reopen_count integer DEFAULT 0 NOT NULL,
            escalated boolean DEFAULT false NOT NULL,
            source text DEFAULT 'portal' NOT NULL,
            external_ref text,
            content_hash bytea,
            version integer DEFAULT 1 NOT NULL,
            search_vector tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('english'::regconfig, subject), 'A'::"char") ||
                setweight(to_tsvector('english'::regconfig, description), 'B'::"char")
            ) STORED,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_tickets PRIMARY KEY (id),
            CONSTRAINT uq_tickets_organization_id_reference UNIQUE (organization_id, reference),
            CONSTRAINT uq_tickets_organization_id_external_ref
                UNIQUE (organization_id, external_ref),
            CONSTRAINT uq_tickets_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT fk_tickets_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_tickets_organization_id_customer_id_customers
                FOREIGN KEY (organization_id, customer_id)
                REFERENCES customers (organization_id, id),
            CONSTRAINT fk_tickets_organization_id_category_id_ticket_categories
                FOREIGN KEY (organization_id, category_id)
                REFERENCES ticket_categories (organization_id, id),
            CONSTRAINT fk_tickets_organization_id_assignee_id_users
                FOREIGN KEY (organization_id, assignee_id) REFERENCES users (organization_id, id),
            CONSTRAINT ck_tickets_reference_format
                CHECK (reference ~ '^[A-Z0-9]{1,10}-[0-9]{6,}$'),
            CONSTRAINT ck_tickets_subject_length
                CHECK (char_length(btrim(subject)) BETWEEN 1 AND 200),
            CONSTRAINT ck_tickets_description_length
                CHECK (char_length(btrim(description)) BETWEEN 1 AND 10000),
            CONSTRAINT ck_tickets_status_valid CHECK (status IN
                ('open', 'in_progress', 'pending', 'resolved', 'closed', 'escalated')),
            CONSTRAINT ck_tickets_priority_valid
                CHECK (priority IN ('low', 'medium', 'high', 'critical')),
            CONSTRAINT ck_tickets_priority_source_valid
                CHECK (priority_source IN ('default', 'ai', 'agent', 'rule')),
            CONSTRAINT ck_tickets_category_source_valid
                CHECK (category_source IS NULL OR category_source IN ('ai', 'agent', 'import')),
            CONSTRAINT ck_tickets_category_has_source
                CHECK ((category_id IS NULL) = (category_source IS NULL)),
            CONSTRAINT ck_tickets_source_valid CHECK (source IN ('portal', 'import', 'api')),
            CONSTRAINT ck_tickets_reopen_count_not_negative CHECK (reopen_count >= 0),
            CONSTRAINT ck_tickets_version_positive CHECK (version >= 1),
            CONSTRAINT ck_tickets_resolved_has_time
                CHECK (status <> 'resolved' OR resolved_at IS NOT NULL),
            CONSTRAINT ck_tickets_closed_has_time
                CHECK (status <> 'closed' OR closed_at IS NOT NULL),
            CONSTRAINT ck_tickets_escalated_is_flagged CHECK (status <> 'escalated' OR escalated),
            CONSTRAINT ck_tickets_external_ref_length
                CHECK (external_ref IS NULL OR char_length(external_ref) BETWEEN 1 AND 200),
            CONSTRAINT ck_tickets_content_hash_is_sha256
                CHECK (content_hash IS NULL OR octet_length(content_hash) = 32)
        );
        CREATE INDEX ix_tickets_organization_id_status_priority
            ON tickets (organization_id, status, priority);
        CREATE INDEX ix_tickets_organization_id_assignee_id_status
            ON tickets (organization_id, assignee_id, status);
        CREATE INDEX ix_tickets_organization_id_created_at
            ON tickets (organization_id, created_at DESC);
        CREATE INDEX ix_tickets_organization_id_customer_id_created_at
            ON tickets (organization_id, customer_id, created_at DESC);
        CREATE INDEX ix_tickets_organization_id_category_id_created_at
            ON tickets (organization_id, category_id, created_at);
        CREATE INDEX ix_tickets_search_vector ON tickets USING gin (search_vector);
        CREATE INDEX ix_tickets_subject_trgm ON tickets USING gin (subject gin_trgm_ops);

        CREATE TABLE ticket_messages (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            ticket_id uuid NOT NULL,
            author_user_id uuid,
            author_type text NOT NULL,
            visibility text DEFAULT 'public' NOT NULL,
            body text NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_ticket_messages PRIMARY KEY (id),
            CONSTRAINT uq_ticket_messages_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT fk_ticket_messages_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_ticket_messages_organization_id_ticket_id_tickets
                FOREIGN KEY (organization_id, ticket_id) REFERENCES tickets (organization_id, id),
            CONSTRAINT fk_ticket_messages_organization_id_author_user_id_users
                FOREIGN KEY (organization_id, author_user_id)
                REFERENCES users (organization_id, id),
            CONSTRAINT ck_ticket_messages_author_type_valid
                CHECK (author_type IN ('customer', 'agent', 'system')),
            CONSTRAINT ck_ticket_messages_visibility_valid
                CHECK (visibility IN ('public', 'internal')),
            CONSTRAINT ck_ticket_messages_customers_write_public_only
                CHECK (visibility = 'public' OR author_type <> 'customer'),
            CONSTRAINT ck_ticket_messages_body_length
                CHECK (char_length(btrim(body)) BETWEEN 1 AND 10000)
        );
        CREATE INDEX ix_ticket_messages_ticket_id_created_at
            ON ticket_messages (ticket_id, created_at);

        CREATE TABLE attachments (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            ticket_id uuid NOT NULL,
            message_id uuid,
            storage_key text NOT NULL,
            original_filename text NOT NULL,
            content_type text NOT NULL,
            size_bytes integer NOT NULL,
            sha256 bytea NOT NULL,
            uploaded_by uuid,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_attachments PRIMARY KEY (id),
            CONSTRAINT uq_attachments_storage_key UNIQUE (storage_key),
            CONSTRAINT uq_attachments_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT fk_attachments_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_attachments_organization_id_ticket_id_tickets
                FOREIGN KEY (organization_id, ticket_id) REFERENCES tickets (organization_id, id),
            CONSTRAINT fk_attachments_organization_id_message_id_ticket_messages
                FOREIGN KEY (organization_id, message_id)
                REFERENCES ticket_messages (organization_id, id),
            CONSTRAINT fk_attachments_organization_id_uploaded_by_users
                FOREIGN KEY (organization_id, uploaded_by) REFERENCES users (organization_id, id),
            CONSTRAINT ck_attachments_content_type_allowed CHECK (content_type IN
                ('image/png', 'image/jpeg', 'application/pdf', 'text/plain')),
            CONSTRAINT ck_attachments_size_within_limit CHECK (size_bytes BETWEEN 1 AND 5242880),
            CONSTRAINT ck_attachments_sha256_length CHECK (octet_length(sha256) = 32),
            CONSTRAINT ck_attachments_original_filename_length
                CHECK (char_length(btrim(original_filename)) BETWEEN 1 AND 255),
            CONSTRAINT ck_attachments_storage_key_format
                CHECK (storage_key ~ '^[A-Za-z0-9/_-]{16,200}$')
        );
        CREATE INDEX ix_attachments_ticket_id ON attachments (ticket_id);
        CREATE INDEX ix_attachments_message_id ON attachments (message_id);

        CREATE TABLE ticket_events (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            ticket_id uuid NOT NULL,
            actor_user_id uuid,
            actor_type text NOT NULL,
            event_type text NOT NULL,
            from_value jsonb,
            to_value jsonb,
            metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_ticket_events PRIMARY KEY (id),
            CONSTRAINT uq_ticket_events_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT fk_ticket_events_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_ticket_events_organization_id_ticket_id_tickets
                FOREIGN KEY (organization_id, ticket_id) REFERENCES tickets (organization_id, id),
            CONSTRAINT fk_ticket_events_organization_id_actor_user_id_users
                FOREIGN KEY (organization_id, actor_user_id)
                REFERENCES users (organization_id, id),
            CONSTRAINT ck_ticket_events_actor_type_valid
                CHECK (actor_type IN ('user', 'ai', 'system')),
            CONSTRAINT ck_ticket_events_user_actor_is_known
                CHECK (actor_type <> 'user' OR actor_user_id IS NOT NULL),
            CONSTRAINT ck_ticket_events_event_type_format
                CHECK (event_type ~ '^[a-z][a-z_]{2,49}$'),
            CONSTRAINT ck_ticket_events_from_value_is_object
                CHECK (from_value IS NULL OR jsonb_typeof(from_value) = 'object'),
            CONSTRAINT ck_ticket_events_to_value_is_object
                CHECK (to_value IS NULL OR jsonb_typeof(to_value) = 'object'),
            CONSTRAINT ck_ticket_events_metadata_is_object
                CHECK (jsonb_typeof(metadata) = 'object')
        );
        CREATE INDEX ix_ticket_events_ticket_id_created_at
            ON ticket_events (ticket_id, created_at);
        CREATE INDEX ix_ticket_events_organization_id_event_type_created_at
            ON ticket_events (organization_id, event_type, created_at);

        CREATE TABLE customer_feedback (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            ticket_id uuid NOT NULL,
            customer_id uuid NOT NULL,
            rating smallint NOT NULL,
            comment text,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_customer_feedback PRIMARY KEY (id),
            CONSTRAINT uq_customer_feedback_ticket_id UNIQUE (ticket_id),
            CONSTRAINT uq_customer_feedback_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT fk_customer_feedback_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_customer_feedback_organization_id_ticket_id_tickets
                FOREIGN KEY (organization_id, ticket_id) REFERENCES tickets (organization_id, id),
            CONSTRAINT fk_customer_feedback_organization_id_customer_id_customers
                FOREIGN KEY (organization_id, customer_id)
                REFERENCES customers (organization_id, id),
            CONSTRAINT ck_customer_feedback_rating_range CHECK (rating BETWEEN 1 AND 5),
            CONSTRAINT ck_customer_feedback_comment_length
                CHECK (comment IS NULL OR char_length(comment) <= 2000)
        );

        CREATE TABLE notifications (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            user_id uuid NOT NULL,
            type text NOT NULL,
            payload jsonb DEFAULT '{}'::jsonb NOT NULL,
            read_at timestamptz,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_notifications PRIMARY KEY (id),
            CONSTRAINT uq_notifications_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT fk_notifications_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_notifications_organization_id_user_id_users
                FOREIGN KEY (organization_id, user_id) REFERENCES users (organization_id, id),
            CONSTRAINT ck_notifications_type_valid CHECK (type IN
                ('ticket_assigned', 'customer_replied', 'ticket_escalated')),
            CONSTRAINT ck_notifications_payload_is_object CHECK (jsonb_typeof(payload) = 'object')
        );
        CREATE INDEX ix_notifications_user_id_read_at_created_at
            ON notifications (user_id, read_at NULLS FIRST, created_at DESC);
        """
    )

    # ---------------------------------------------------------------------------- triggers
    for table in ("ticket_categories", "tickets"):
        op.execute(
            f"CREATE TRIGGER set_updated_at BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
        )
    op.execute(
        "CREATE TRIGGER bump_version BEFORE UPDATE ON tickets "
        "FOR EACH ROW EXECUTE FUNCTION bump_ticket_version()"
    )
    op.execute(
        "CREATE TRIGGER ticket_events_append_only BEFORE UPDATE OR DELETE ON ticket_events "
        "FOR EACH ROW EXECUTE FUNCTION reject_ticket_event_change()"
    )
    op.execute(
        "CREATE TRIGGER ticket_events_no_truncate BEFORE TRUNCATE ON ticket_events "
        "FOR EACH STATEMENT EXECUTE FUNCTION reject_ticket_event_change()"
    )

    # ------------------------------------------------------------------ row-level security
    for table in TABLES:
        for statement in tenant_rls_statements(table):
            op.execute(statement)

    # --------------------------------------------------------------------------- privileges
    # Default privileges (DB init script) grant the app SELECT, INSERT, UPDATE, DELETE.
    for table in ("ticket_categories", "ticket_sequences", "tickets", "customer_feedback"):
        op.execute(f"REVOKE DELETE ON {table} FROM {APP_ROLE}")
    for table in ("ticket_messages", "ticket_events"):  # immutable once written
        op.execute(f"REVOKE UPDATE, DELETE ON {table} FROM {APP_ROLE}")
    for function in ("bump_ticket_version()", "reject_ticket_event_change()"):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")

    # ----------------------------------------------------------------------------- backfill
    # Existing organisations get the defaults, written under their own organisation context so
    # RLS applies as usual. Offline (--sql) mode cannot read the organisations: it emits the
    # schema only, and the backfill runs when the migration is applied online.
    if context.is_offline_mode():
        return
    bind = op.get_bind()
    organisations = bind.execute(sa.text("SELECT id, slug::text FROM organizations")).all()
    for org_id, slug in organisations:
        bind.execute(sa.text("SELECT set_config('app.org_id', :org, true)"), {"org": str(org_id)})
        for key, name in DEFAULT_CATEGORIES:
            bind.execute(
                sa.text(
                    "INSERT INTO ticket_categories (id, organization_id, key, name, ml_label) "
                    "VALUES (:id, :org, :key, :name, :key)"
                ),
                {"id": uuid7(), "org": org_id, "key": key, "name": name},
            )
        bind.execute(
            sa.text("INSERT INTO ticket_sequences (organization_id, prefix) VALUES (:org, :p)"),
            {"org": org_id, "p": _prefix(slug)},
        )
    bind.execute(sa.text("SELECT set_config('app.org_id', '', true)"))


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    for function in ("reject_ticket_event_change()", "bump_ticket_version()"):
        op.execute(f"DROP FUNCTION {function}")
