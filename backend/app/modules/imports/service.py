"""Import jobs for admins (P11; FR-10.1 to FR-10.7): upload, mapping, dry run, import, cancel.

State machine (the worker owns ``validating`` and ``importing``):

    uploaded --validate--> validating --> ready --start--> importing --> completed
       ^  mapping change        |           |                  |
       +------------------------+-----------+   failed <-------+ (the file is kept: run again)
    any state but completed/cancelled --cancel--> cancelled

An import always follows a dry run of the current mapping (``ready``), so the counts the admin
saw are what the import will do, give or take rows that became duplicates in between (checked
again inside the import's transaction). Uploads are limited per organisation
(``import_uploads_per_hour``, default 5: SECURITY_DESIGN.md §6). The stored file is dropped once
the job completes or is cancelled.
"""

import unicodedata
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import PurePosixPath, PureWindowsPath
from typing import Final

import anyio.to_thread
from sqlalchemy import Select, delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.ids import uuid7
from app.core.tenancy import TenantContext
from app.modules.audit.recorder import record_audit
from app.modules.auth.errors import RateLimitedError
from app.modules.imports import csvfile
from app.modules.imports.csvfile import ImportFileError
from app.modules.imports.fields import mapping_problems, suggest_mapping
from app.modules.imports.models import (
    CANCELLED,
    FAILED,
    IMPORTING,
    READY,
    UPLOADED,
    VALIDATING,
    ImportJob,
    ImportRowError,
)
from app.modules.imports.pipeline import file_digest

LIST_LIMIT: Final = 50
ISSUES_LIMIT: Final = 200
CSV_EXTENSIONS: Final = (".csv", ".tsv", ".txt")
_MAPPABLE: Final = (UPLOADED, READY, FAILED)
_CANCELLABLE: Final = (UPLOADED, VALIDATING, READY, IMPORTING, FAILED)


class ImportFileRejectedError(AppError):
    status_code = 422
    error_type = "import-file-rejected"
    title = "The file cannot be imported"


class ImportStateError(ConflictError):
    error_type = "import-state"


def clean_filename(name: str) -> str:
    """The last path component, NFC, without control characters; ``import.csv`` if empty."""
    base = PureWindowsPath(PurePosixPath(name).name).name
    base = "".join(ch for ch in unicodedata.normalize("NFC", base) if ch.isprintable()).strip()
    return base[:255] or "import.csv"


class ImportService:
    def __init__(
        self,
        session: AsyncSession,
        context: TenantContext,
        *,
        clock: Callable[[], datetime],
        client_ip: str | None,
        uploads_per_hour: int = 5,
    ) -> None:
        self._uploads_per_hour = uploads_per_hour
        self._session = session
        self._context = context
        self._org = context.organization_id
        self._clock = clock
        self._client_ip = client_ip

    def _audit(self, action: str, job: ImportJob, **details: object) -> None:
        record_audit(
            self._session,
            organization_id=self._org,
            actor_user_id=self._context.user_id,
            action=action,
            entity_type="import_job",
            entity_id=job.id,
            client_ip=self._client_ip,
            now=self._clock(),
            **details,
        )

    def _jobs(self) -> Select[ImportJob]:
        return (
            select(ImportJob)
            .where(ImportJob.organization_id == self._org)
            .options(defer(ImportJob.file_content))
        )

    async def _check_rate(self, now: datetime) -> None:
        since = now - timedelta(hours=1)
        recent = list(
            await self._session.scalars(
                select(ImportJob.created_at)
                .where(ImportJob.organization_id == self._org, ImportJob.created_at > since)
                .order_by(ImportJob.created_at)
            )
        )
        if len(recent) >= self._uploads_per_hour:
            wait = recent[-self._uploads_per_hour] + timedelta(hours=1) - now
            raise RateLimitedError(int(wait.total_seconds()) + 1)

    async def upload(self, filename: str, content: bytes) -> ImportJob:
        name = clean_filename(filename)
        if not name.lower().endswith(CSV_EXTENSIONS):
            raise ImportFileRejectedError("Upload a .csv file (or .tsv/.txt with CSV content).")
        now = self._clock()
        await self._check_rate(now)
        try:
            sniffed = await anyio.to_thread.run_sync(csvfile.sniff, content)
        except ImportFileError as error:
            raise ImportFileRejectedError(str(error)) from None
        job = ImportJob(
            id=uuid7(),
            organization_id=self._org,
            uploaded_by=self._context.user_id,
            original_filename=name,
            file_size=len(content),
            file_sha256=file_digest(content),
            file_content=content,
            encoding=sniffed.encoding,
            delimiter=sniffed.delimiter,
            headers=sniffed.headers,
            preview=sniffed.preview,
            total_rows=sniffed.total_rows,
            column_mapping=suggest_mapping(sniffed.headers),
            options={"day_first": True, "analyse": False},
            status=UPLOADED,
            created_at=now,
            updated_at=now,
        )
        self._session.add(job)
        await self._session.flush()
        self._audit(
            "import_uploaded", job, filename=name, size=len(content), rows=sniffed.total_rows
        )
        return await self.get(job.id)

    async def recent(self) -> list[ImportJob]:
        query = self._jobs().order_by(ImportJob.created_at.desc(), ImportJob.id.desc())
        return list(await self._session.scalars(query.limit(LIST_LIMIT)))

    async def get(self, job_id: uuid.UUID, *, lock: bool = False) -> ImportJob:
        query = self._jobs().where(ImportJob.id == job_id)
        if lock:
            # NO KEY UPDATE: a running import holds KEY SHARE on the job (its tickets refer to
            # it); FOR UPDATE would make a cancel wait for the whole import.
            query = query.with_for_update(key_share=True)
        job = await self._session.scalar(query.execution_options(populate_existing=True))
        if job is None:
            raise NotFoundError()
        return job

    @staticmethod
    def _require(job: ImportJob, allowed: tuple[str, ...], action: str) -> None:
        if job.status not in allowed:
            raise ImportStateError(f"An import that is {job.status} cannot {action}.")

    async def set_mapping(
        self, job_id: uuid.UUID, mapping: dict[str, str], options: dict[str, bool]
    ) -> ImportJob:
        job = await self.get(job_id, lock=True)
        self._require(job, _MAPPABLE, "change its mapping")
        if job.column_mapping != mapping or job.options != options or job.status != UPLOADED:
            await self._session.execute(
                update(ImportJob)
                .where(ImportJob.id == job.id)
                .values(
                    column_mapping=mapping,
                    options=options,
                    status=UPLOADED,
                    validated_at=None,
                    failure_reason=None,
                )
            )
        return await self.get(job.id)

    async def request_validation(self, job_id: uuid.UUID) -> ImportJob:
        job = await self.get(job_id, lock=True)
        self._require(job, _MAPPABLE, "be checked")
        problems = mapping_problems(job.column_mapping, job.headers)
        if problems:
            raise ImportStateError("The mapping is incomplete: " + " ".join(problems))
        await self._session.execute(
            delete(ImportRowError).where(ImportRowError.import_job_id == job.id)
        )
        await self._session.execute(
            update(ImportJob)
            .where(ImportJob.id == job.id)
            .values(
                status=VALIDATING,
                processed_rows=0,
                valid_rows=0,
                duplicate_rows=0,
                error_rows=0,
                imported_rows=0,
                created_customers=0,
                failure_reason=None,
                validated_at=None,
                finished_at=None,
            )
        )
        return await self.get(job.id)

    async def start(self, job_id: uuid.UUID) -> ImportJob:
        job = await self.get(job_id, lock=True)
        self._require(job, (READY,), "be imported (run the dry run first)")
        if job.valid_rows == 0:
            raise ImportStateError("The dry run found no rows to import.")
        options = dict(job.options) | {"started_by": str(self._context.user_id)}
        try:
            async with self._session.begin_nested():
                await self._session.execute(
                    update(ImportJob)
                    .where(ImportJob.id == job.id)
                    .values(
                        status=IMPORTING,
                        options=options,
                        started_at=self._clock(),
                        processed_rows=0,
                        imported_rows=0,
                    )
                )
        except IntegrityError:
            raise ImportStateError(
                "Another import is running for your organisation; wait for it to finish."
            ) from None
        self._audit("import_started", job, valid_rows=job.valid_rows)
        return await self.get(job.id)

    async def cancel(self, job_id: uuid.UUID) -> ImportJob:
        job = await self.get(job_id, lock=True)
        self._require(job, _CANCELLABLE, "be cancelled")
        previous = job.status
        await self._session.execute(
            update(ImportJob)
            .where(ImportJob.id == job.id)
            .values(status=CANCELLED, file_content=None, finished_at=self._clock())
        )
        self._audit("import_cancelled", job, previous=previous)
        return await self.get(job.id)

    async def issues(
        self, job_id: uuid.UUID, *, kind: str | None, limit: int = ISSUES_LIMIT
    ) -> list[ImportRowError]:
        job = await self.get(job_id)
        query = select(ImportRowError).where(
            ImportRowError.organization_id == self._org, ImportRowError.import_job_id == job.id
        )
        if kind is not None:
            query = query.where(ImportRowError.kind == kind)
        query = query.order_by(ImportRowError.row_number).limit(limit)
        return list(await self._session.scalars(query))

    async def all_issues(self, job_id: uuid.UUID) -> tuple[ImportJob, list[ImportRowError]]:
        job = await self.get(job_id)
        rows = await self.issues(job.id, kind=None, limit=1_000_000)
        self._audit("import_errors_exported", job, rows=len(rows))
        return job, rows
