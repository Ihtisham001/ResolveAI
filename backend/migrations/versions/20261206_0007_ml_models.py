"""Model registry: ``ml_models`` (P5-T7, docs/DATABASE_DESIGN.md §3.3).

Global, not organisation-owned: one platform-wide list of model versions, so no RLS (declared in
the security registry's GLOBAL_TABLES). The app role (API and worker) may only read it; versions
are registered and activated by the operator command ``python -m app.modules.ml_models``, which
uses the owner role like migrations do. At most one version per task is active (partial unique
index). Rows are never deleted, so every stored prediction keeps a valid ``model_id``.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ml_models (
            id uuid NOT NULL,
            task text NOT NULL,
            name text NOT NULL,
            version text NOT NULL,
            artifact_uri text NOT NULL,
            sha256 text NOT NULL,
            metrics jsonb DEFAULT '{}'::jsonb NOT NULL,
            dataset_ref text NOT NULL,
            training_config jsonb DEFAULT '{}'::jsonb NOT NULL,
            is_active boolean DEFAULT false NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_ml_models PRIMARY KEY (id),
            CONSTRAINT uq_ml_models_task_name_version UNIQUE (task, name, version),
            CONSTRAINT ck_ml_models_task_known
                CHECK (task IN ('classification', 'sentiment', 'embedding', 'llm')),
            CONSTRAINT ck_ml_models_name_format CHECK (name ~ '^[a-z0-9][a-z0-9._-]{0,99}$'),
            CONSTRAINT ck_ml_models_version_format
                CHECK (version ~ '^[a-z0-9][a-z0-9._-]{0,99}$'),
            CONSTRAINT ck_ml_models_artifact_uri_https CHECK (artifact_uri ~ '^https://'),
            CONSTRAINT ck_ml_models_sha256_format CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_ml_models_metrics_is_object CHECK (jsonb_typeof(metrics) = 'object'),
            CONSTRAINT ck_ml_models_training_config_is_object
                CHECK (jsonb_typeof(training_config) = 'object')
        );
        CREATE UNIQUE INDEX uq_ml_models_one_active_per_task ON ml_models (task) WHERE is_active;
        """
    )
    # Default privileges (DB init script) grant the app SELECT, INSERT, UPDATE, DELETE.
    op.execute(f"REVOKE INSERT, UPDATE, DELETE ON ml_models FROM {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP TABLE ml_models")
