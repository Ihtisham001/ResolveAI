"""Historical import jobs and their row issues (P11, migration 0017)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import created_at, updated_at
from app.modules.tickets.models import _org_fk

UPLOADED = "uploaded"
VALIDATING = "validating"
READY = "ready"
IMPORTING = "importing"
COMPLETED = "completed"
FAILED = "failed"
CANCELLED = "cancelled"
IMPORT_STATUSES = (UPLOADED, VALIDATING, READY, IMPORTING, COMPLETED, FAILED, CANCELLED)
# The worker owns a job in these states; the page polls them.
RUNNING_STATUSES = (VALIDATING, IMPORTING)
ENCODINGS = ("utf-8", "utf-16", "windows-1252")
DELIMITERS = (",", ";", "\t", "|")
ROW_ISSUE_KINDS = ("error", "duplicate")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class ImportJob(Base):
    """One uploaded CSV, its mapping, counters and status; never deleted by the app."""

    __tablename__ = "import_jobs"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        _org_fk(["uploaded_by"], "users"),
        CheckConstraint(_in("status", IMPORT_STATUSES), name="status_valid"),
        CheckConstraint("char_length(original_filename) BETWEEN 1 AND 255", name="filename_length"),
        CheckConstraint("octet_length(file_sha256) = 32", name="file_sha256_length"),
        CheckConstraint("file_size > 0", name="file_size_valid"),
        CheckConstraint(
            "file_content IS NOT NULL OR status IN ('completed', 'cancelled')",
            name="file_kept_until_done",
        ),
        CheckConstraint(_in("encoding", ENCODINGS), name="encoding_valid"),
        CheckConstraint("delimiter IN (',', ';', E'\\t', '|')", name="delimiter_valid"),
        CheckConstraint("jsonb_typeof(headers) = 'array'", name="headers_is_array"),
        CheckConstraint("jsonb_typeof(preview) = 'array'", name="preview_is_array"),
        CheckConstraint("jsonb_typeof(column_mapping) = 'object'", name="mapping_is_object"),
        CheckConstraint("jsonb_typeof(options) = 'object'", name="options_is_object"),
        CheckConstraint(
            "total_rows >= 0 AND processed_rows >= 0 AND valid_rows >= 0 "
            "AND duplicate_rows >= 0 AND error_rows >= 0 AND imported_rows >= 0 "
            "AND created_customers >= 0",
            name="counts_valid",
        ),
        CheckConstraint(
            "failure_reason IS NULL OR char_length(failure_reason) <= 500",
            name="failure_reason_length",
        ),
        Index(
            "ix_import_jobs_organization_id_created_at",
            "organization_id",
            text("created_at DESC"),
            text("id DESC"),
        ),
        Index(
            "uq_import_jobs_one_importing_per_organization",
            "organization_id",
            unique=True,
            postgresql_where=text("status = 'importing'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    uploaded_by: Mapped[uuid.UUID]
    original_filename: Mapped[str] = mapped_column(Text)
    file_size: Mapped[int] = mapped_column(Integer)
    file_sha256: Mapped[bytes] = mapped_column(LargeBinary)
    # Deferred loading is not needed: list queries select columns explicitly (service.py).
    file_content: Mapped[bytes | None] = mapped_column(LargeBinary)
    encoding: Mapped[str] = mapped_column(Text)
    delimiter: Mapped[str] = mapped_column(Text)
    headers: Mapped[list[str]] = mapped_column(JSONB)
    preview: Mapped[list[list[str]]] = mapped_column(JSONB)
    total_rows: Mapped[int] = mapped_column(Integer)
    column_mapping: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'uploaded'"))
    processed_rows: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    valid_rows: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    duplicate_rows: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    error_rows: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    imported_rows: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_customers: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    validated_at: Mapped[datetime | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class ImportRowError(Base):
    """A row the dry run refused or found already present; replaced by the next dry run."""

    __tablename__ = "import_row_errors"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "import_job_id"],
            ["import_jobs.organization_id", "import_jobs.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint(_in("kind", ROW_ISSUE_KINDS), name="kind_valid"),
        CheckConstraint("row_number >= 1", name="row_number_positive"),
        CheckConstraint("jsonb_typeof(errors) = 'array'", name="errors_is_array"),
        CheckConstraint("jsonb_typeof(raw_row) = 'object'", name="raw_row_is_object"),
        Index(
            "ix_import_row_errors_organization_id_import_job_id_row_number",
            "organization_id",
            "import_job_id",
            "row_number",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    import_job_id: Mapped[uuid.UUID]
    row_number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text)
    errors: Mapped[list[dict[str, str]]] = mapped_column(JSONB)
    raw_row: Mapped[dict[str, str]] = mapped_column(JSONB)
