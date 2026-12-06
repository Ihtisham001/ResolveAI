"""``ml_models``: the global model registry (P5-T7, migration 0007).

Not organisation-owned and read-only for the app role; see the migration for the security model.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, Index, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, uuid_pk

TASKS = ("classification", "sentiment", "embedding", "llm")
_SLUG = "'^[a-z0-9][a-z0-9._-]{0,99}$'"


class MlModel(Base):
    __tablename__ = "ml_models"
    __table_args__ = (
        UniqueConstraint("task", "name", "version"),
        CheckConstraint(
            "task IN ('classification', 'sentiment', 'embedding', 'llm')", name="task_known"
        ),
        CheckConstraint(f"name ~ {_SLUG}", name="name_format"),
        CheckConstraint(f"version ~ {_SLUG}", name="version_format"),
        CheckConstraint("artifact_uri ~ '^https://'", name="artifact_uri_https"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
        CheckConstraint("jsonb_typeof(metrics) = 'object'", name="metrics_is_object"),
        CheckConstraint(
            "jsonb_typeof(training_config) = 'object'", name="training_config_is_object"
        ),
        Index(
            "uq_ml_models_one_active_per_task",
            "task",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    task: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    version: Mapped[str] = mapped_column(Text)
    artifact_uri: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(Text)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    dataset_ref: Mapped[str] = mapped_column(Text)
    training_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    is_active: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = created_at()
