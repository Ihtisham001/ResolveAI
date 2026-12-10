"""Daily ticket metrics and business insights (P10-T1, P10-T2; FR-9.1, FR-9.2, FR-9.4).

* ``daily_ticket_metrics``: one row per organisation, local day and scope (``all``, or one
  category's id) with any activity. Derived data: the nightly job deletes and rebuilds a window
  of recent days in one transaction, so re-runs are idempotent and late changes (resolutions,
  sentiment) are picked up. Days without a row had no activity.
* ``business_insights``: what a detector found, with the values, comparison periods, score and
  the evidence behind it, a template narrative and a status (new, acknowledged, dismissed). Unique
  per (organisation, type, metric, scope, current period), so re-runs update instead of
  duplicating; status survives re-runs. Never deleted by the app.
* ``insight_organizations()``: SECURITY DEFINER, returns organisation ids only, for the nightly
  job; each organisation is then processed in a session bound to it (RLS).

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

from app.core.tenancy import tenant_rls_statements

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"
LISTER = "insight_organizations()"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE daily_ticket_metrics (
            organization_id uuid NOT NULL,
            metric_date date NOT NULL,
            scope_key text NOT NULL,
            category_id uuid,
            tickets_created integer DEFAULT 0 NOT NULL,
            tickets_resolved integer DEFAULT 0 NOT NULL,
            median_resolution_seconds double precision,
            analysed integer DEFAULT 0 NOT NULL,
            negative integer DEFAULT 0 NOT NULL,
            escalations integer DEFAULT 0 NOT NULL,
            computed_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_daily_ticket_metrics
                PRIMARY KEY (organization_id, metric_date, scope_key),
            CONSTRAINT fk_daily_ticket_metrics_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_daily_ticket_metrics_organization_id_category_id_ticket_categories
                FOREIGN KEY (organization_id, category_id)
                REFERENCES ticket_categories (organization_id, id),
            CONSTRAINT ck_daily_ticket_metrics_scope_valid CHECK (
                (scope_key = 'all' AND category_id IS NULL)
                OR scope_key = category_id::text
            ),
            CONSTRAINT ck_daily_ticket_metrics_counts_valid CHECK (
                tickets_created >= 0 AND tickets_resolved >= 0 AND escalations >= 0
                AND negative BETWEEN 0 AND analysed
            )
        );

        CREATE TABLE business_insights (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            insight_type text NOT NULL,
            metric text NOT NULL,
            scope_key text NOT NULL,
            category_id uuid,
            current_start date NOT NULL,
            current_end date NOT NULL,
            baseline_start date NOT NULL,
            baseline_end date NOT NULL,
            current_value double precision NOT NULL,
            baseline_value double precision NOT NULL,
            change_pct double precision,
            score double precision NOT NULL,
            evidence jsonb NOT NULL,
            narrative text NOT NULL,
            narrative_source text DEFAULT 'template' NOT NULL,
            detector_version text NOT NULL,
            status text DEFAULT 'new' NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_business_insights PRIMARY KEY (id),
            CONSTRAINT uq_business_insights_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT uq_business_insights_finding UNIQUE (
                organization_id, insight_type, metric, scope_key, current_start, current_end
            ),
            CONSTRAINT fk_business_insights_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_business_insights_organization_id_category_id_ticket_categories
                FOREIGN KEY (organization_id, category_id)
                REFERENCES ticket_categories (organization_id, id),
            CONSTRAINT ck_business_insights_type_valid CHECK (
                insight_type IN ('volume_spike', 'sentiment_shift', 'resolution_time_increase')
            ),
            CONSTRAINT ck_business_insights_scope_valid CHECK (
                (scope_key = 'all' AND category_id IS NULL)
                OR scope_key = category_id::text
            ),
            CONSTRAINT ck_business_insights_periods_valid CHECK (
                baseline_start <= baseline_end AND baseline_end < current_start
                AND current_start <= current_end
            ),
            CONSTRAINT ck_business_insights_narrative_source_valid
                CHECK (narrative_source IN ('template', 'llm')),
            CONSTRAINT ck_business_insights_status_valid
                CHECK (status IN ('new', 'acknowledged', 'dismissed'))
        );
        CREATE INDEX ix_business_insights_organization_id_status_current_end
            ON business_insights (organization_id, status, current_end);
        CREATE TRIGGER set_updated_at BEFORE UPDATE ON business_insights
            FOR EACH ROW EXECUTE FUNCTION set_updated_at();
        """
    )
    for table in ("daily_ticket_metrics", "business_insights"):
        for statement in tenant_rls_statements(table):
            op.execute(statement)
    op.execute(f"REVOKE DELETE ON business_insights FROM {APP_ROLE}")

    # Organisation ids only; organizations already has the owner-only owner_resolver_lookup
    # SELECT policy (0002) that a SECURITY DEFINER function needs under forced RLS.
    op.execute(
        """
        CREATE FUNCTION insight_organizations()
        RETURNS TABLE (organization_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            SELECT o.id FROM organizations o ORDER BY o.id
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {LISTER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {LISTER} TO {APP_ROLE}")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {LISTER}")
    op.execute("DROP TABLE business_insights")
    op.execute("DROP TABLE daily_ticket_metrics")
