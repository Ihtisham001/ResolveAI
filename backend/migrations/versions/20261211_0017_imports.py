"""Historical ticket import (P11; FR-10.1 to FR-10.8; DATABASE_DESIGN.md §3.4).

* ``import_jobs``: one uploaded CSV and its lifecycle (uploaded, validating, ready, importing,
  completed, failed, cancelled). The file itself is kept in ``file_content`` (D-P11T1-1: the API
  and the worker share no disk on the hosted demo) until the job completes or is cancelled (a
  failed job keeps it, so it can be run again). The sniffed encoding, delimiter, headers and
  preview rows are stored at upload. Counters are kept up to date by the worker so the page can
  show progress. Never deleted by the app.
* ``import_row_errors``: rows the dry run refused (``error``) or found already present
  (``duplicate``), with the reasons and the raw values, at most ``MAX_STORED_ROW_ISSUES`` per job
  (the counters stay exact). A new dry run replaces them, so the app may delete these rows.
* ``tickets.import_job_id``: which import created a ticket (auditability); with an index on
  ``(organization_id, content_hash)`` for the duplicate check of rows without an external id.
* At most one import per organisation is ``importing`` at a time (partial unique index).
* ``stalled_import_jobs()``: SECURITY DEFINER, identifiers of jobs the worker owns
  (validating, importing) that have not moved for a while, so the sweep can queue them again
  after a lost enqueue or a worker restart; the owner gets a SELECT-only lookup policy.
* ``ticket_ai_analyses.reason`` accepts ``import``: analysis queued for imported tickets
  (FR-10.8, when the import asks for it).

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-11
"""

from collections.abc import Sequence

from alembic import op

from app.core.tenancy import tenant_rls_statements

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"
SWEEPER = "stalled_import_jobs(timestamptz, integer)"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE import_jobs (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            uploaded_by uuid NOT NULL,
            original_filename text NOT NULL,
            file_size integer NOT NULL,
            file_sha256 bytea NOT NULL,
            file_content bytea,
            encoding text NOT NULL,
            delimiter text NOT NULL,
            headers jsonb NOT NULL,
            preview jsonb NOT NULL,
            total_rows integer NOT NULL,
            column_mapping jsonb DEFAULT '{}'::jsonb NOT NULL,
            options jsonb DEFAULT '{}'::jsonb NOT NULL,
            status text DEFAULT 'uploaded' NOT NULL,
            processed_rows integer DEFAULT 0 NOT NULL,
            valid_rows integer DEFAULT 0 NOT NULL,
            duplicate_rows integer DEFAULT 0 NOT NULL,
            error_rows integer DEFAULT 0 NOT NULL,
            imported_rows integer DEFAULT 0 NOT NULL,
            created_customers integer DEFAULT 0 NOT NULL,
            failure_reason text,
            validated_at timestamptz,
            started_at timestamptz,
            finished_at timestamptz,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_import_jobs PRIMARY KEY (id),
            CONSTRAINT uq_import_jobs_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT fk_import_jobs_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_import_jobs_organization_id_uploaded_by_users
                FOREIGN KEY (organization_id, uploaded_by) REFERENCES users (organization_id, id),
            CONSTRAINT ck_import_jobs_status_valid CHECK (
                status IN ('uploaded', 'validating', 'ready', 'importing', 'completed', 'failed',
                           'cancelled')
            ),
            CONSTRAINT ck_import_jobs_filename_length
                CHECK (char_length(original_filename) BETWEEN 1 AND 255),
            CONSTRAINT ck_import_jobs_file_sha256_length CHECK (octet_length(file_sha256) = 32),
            CONSTRAINT ck_import_jobs_file_size_valid CHECK (file_size > 0),
            CONSTRAINT ck_import_jobs_file_kept_until_done CHECK (
                file_content IS NOT NULL OR status IN ('completed', 'cancelled')
            ),
            CONSTRAINT ck_import_jobs_encoding_valid
                CHECK (encoding IN ('utf-8', 'utf-16', 'windows-1252')),
            CONSTRAINT ck_import_jobs_delimiter_valid CHECK (delimiter IN (',', ';', E'\\t', '|')),
            CONSTRAINT ck_import_jobs_headers_is_array CHECK (jsonb_typeof(headers) = 'array'),
            CONSTRAINT ck_import_jobs_preview_is_array CHECK (jsonb_typeof(preview) = 'array'),
            CONSTRAINT ck_import_jobs_mapping_is_object
                CHECK (jsonb_typeof(column_mapping) = 'object'),
            CONSTRAINT ck_import_jobs_options_is_object CHECK (jsonb_typeof(options) = 'object'),
            CONSTRAINT ck_import_jobs_counts_valid CHECK (
                total_rows >= 0 AND processed_rows >= 0 AND valid_rows >= 0
                AND duplicate_rows >= 0 AND error_rows >= 0 AND imported_rows >= 0
                AND created_customers >= 0
            ),
            CONSTRAINT ck_import_jobs_failure_reason_length
                CHECK (failure_reason IS NULL OR char_length(failure_reason) <= 500)
        );
        CREATE INDEX ix_import_jobs_organization_id_created_at
            ON import_jobs (organization_id, created_at DESC, id DESC);
        CREATE UNIQUE INDEX uq_import_jobs_one_importing_per_organization
            ON import_jobs (organization_id) WHERE status = 'importing';
        CREATE TRIGGER set_updated_at BEFORE UPDATE ON import_jobs
            FOR EACH ROW EXECUTE FUNCTION set_updated_at();

        CREATE TABLE import_row_errors (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            import_job_id uuid NOT NULL,
            row_number integer NOT NULL,
            kind text NOT NULL,
            errors jsonb NOT NULL,
            raw_row jsonb NOT NULL,
            CONSTRAINT pk_import_row_errors PRIMARY KEY (id),
            CONSTRAINT fk_import_row_errors_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_import_row_errors_organization_id_import_job_id_import_jobs
                FOREIGN KEY (organization_id, import_job_id)
                REFERENCES import_jobs (organization_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_import_row_errors_kind_valid CHECK (kind IN ('error', 'duplicate')),
            CONSTRAINT ck_import_row_errors_row_number_positive CHECK (row_number >= 1),
            CONSTRAINT ck_import_row_errors_errors_is_array CHECK (jsonb_typeof(errors) = 'array'),
            CONSTRAINT ck_import_row_errors_raw_row_is_object
                CHECK (jsonb_typeof(raw_row) = 'object')
        );
        CREATE INDEX ix_import_row_errors_organization_id_import_job_id_row_number
            ON import_row_errors (organization_id, import_job_id, row_number);

        ALTER TABLE tickets ADD COLUMN import_job_id uuid;
        ALTER TABLE tickets ADD CONSTRAINT fk_tickets_organization_id_import_job_id_import_jobs
            FOREIGN KEY (organization_id, import_job_id)
            REFERENCES import_jobs (organization_id, id);
        ALTER TABLE tickets ADD CONSTRAINT ck_tickets_import_job_only_for_imports
            CHECK (import_job_id IS NULL OR source = 'import');
        CREATE INDEX ix_tickets_organization_id_import_job_id
            ON tickets (organization_id, import_job_id) WHERE import_job_id IS NOT NULL;
        CREATE INDEX ix_tickets_organization_id_content_hash
            ON tickets (organization_id, content_hash) WHERE content_hash IS NOT NULL;
        """
    )
    for table in ("import_jobs", "import_row_errors"):
        for statement in tenant_rls_statements(table):
            op.execute(statement)
    op.execute(f"REVOKE DELETE ON import_jobs FROM {APP_ROLE}")
    op.execute(
        """
        CREATE FUNCTION stalled_import_jobs(p_before timestamptz, p_limit integer)
        RETURNS TABLE (organization_id uuid, import_job_id uuid, status text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            SELECT j.organization_id, j.id, j.status FROM import_jobs j
            WHERE j.status IN ('validating', 'importing') AND j.updated_at < p_before
            ORDER BY j.updated_at
            LIMIT least(greatest(p_limit, 0), 100)
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SWEEPER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SWEEPER} TO {APP_ROLE}")
    op.execute(
        "CREATE POLICY owner_sweeper_lookup ON import_jobs FOR SELECT TO CURRENT_USER USING (true)"
    )
    op.execute(
        """
        ALTER TABLE ticket_ai_analyses DROP CONSTRAINT ck_ticket_ai_analyses_reason_valid;
        ALTER TABLE ticket_ai_analyses ADD CONSTRAINT ck_ticket_ai_analyses_reason_valid
            CHECK (reason IN ('created', 'sweep', 'manual', 'import'));
        """
    )


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {SWEEPER}")
    op.execute(
        """
        ALTER TABLE ticket_ai_analyses DROP CONSTRAINT ck_ticket_ai_analyses_reason_valid;
        ALTER TABLE ticket_ai_analyses ADD CONSTRAINT ck_ticket_ai_analyses_reason_valid
            CHECK (reason IN ('created', 'sweep', 'manual'));
        """
    )
    op.execute("DROP INDEX ix_tickets_organization_id_content_hash")
    op.execute("DROP INDEX ix_tickets_organization_id_import_job_id")
    op.execute("ALTER TABLE tickets DROP CONSTRAINT ck_tickets_import_job_only_for_imports")
    op.execute(
        "ALTER TABLE tickets DROP CONSTRAINT fk_tickets_organization_id_import_job_id_import_jobs"
    )
    op.execute("ALTER TABLE tickets DROP COLUMN import_job_id")
    op.execute("DROP TABLE import_row_errors")
    op.execute("DROP TABLE import_jobs")
