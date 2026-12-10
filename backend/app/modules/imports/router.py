"""Import API (P11; FR-10.1 to FR-10.7; API_DESIGN.md "Imports"). Admins: ``imports.manage``.

The upload is the CSV itself as the request body (``Content-Type: text/csv``) with the file name
in the query (D-P11T1-3): no multipart framing to parse, and the body is read while it streams
in, refused at the first byte over ``MAX_FILE_BYTES``.
"""

import csv
import io
import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response
from starlette.requests import ClientDisconnect

from app.core.errors import AppError
from app.modules.auth.dependencies import (
    Auth,
    ClientIp,
    CurrentContext,
    SettingsDep,
    TenantDb,
    require,
)
from app.modules.imports.csvfile import MAX_FILE_BYTES
from app.modules.imports.fields import FIELDS, mapping_problems, suggest_mapping
from app.modules.imports.jobs import enqueue_import
from app.modules.imports.models import ImportJob, ImportRowError
from app.modules.imports.schemas import (
    ImportCounts,
    ImportFieldOut,
    ImportJobDetailOut,
    ImportJobOut,
    ImportMappingIn,
    ImportOptions,
    ImportRowIssueOut,
    IssueKind,
    RowIssueDetail,
)
from app.modules.imports.service import ImportService
from app.modules.tickets.errors import ContentTooLargeError

router = APIRouter(tags=["imports"], dependencies=[require("imports.manage")])

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


class CsvRequiredError(AppError):
    status_code = 415
    error_type = "unsupported-media-type"
    title = "Unsupported media type"

    def __init__(self) -> None:
        super().__init__("Send the file as the request body with Content-Type: text/csv.")


def get_service(
    db: TenantDb, context: CurrentContext, auth: Auth, ip: ClientIp, settings: SettingsDep
) -> ImportService:
    return ImportService(
        db, context, clock=auth.now, client_ip=ip,
        uploads_per_hour=settings.import_uploads_per_hour,
    )  # fmt: skip


Service = Annotated[ImportService, Depends(get_service)]


def _counts(job: ImportJob) -> ImportCounts:
    return ImportCounts(
        total=job.total_rows,
        processed=job.processed_rows,
        valid=job.valid_rows,
        duplicates=job.duplicate_rows,
        errors=job.error_rows,
        imported=job.imported_rows,
        new_customers=job.created_customers,
    )


def _summary(job: ImportJob) -> dict[str, object]:
    return {
        "id": job.id,
        "original_filename": job.original_filename,
        "file_size": job.file_size,
        "status": job.status,
        "counts": _counts(job),
        "failure_reason": job.failure_reason,
        "uploaded_by": job.uploaded_by,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
        "validated_at": job.validated_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }


def _detail(job: ImportJob) -> ImportJobDetailOut:
    options = {k: v for k, v in job.options.items() if k in ImportOptions.model_fields}
    return ImportJobDetailOut.model_validate(
        _summary(job)
        | {
            "encoding": job.encoding,
            "delimiter": job.delimiter,
            "headers": job.headers,
            "preview": job.preview,
            "mapping": job.column_mapping,
            "suggested_mapping": suggest_mapping(job.headers),
            "mapping_problems": mapping_problems(job.column_mapping, job.headers),
            "options": ImportOptions.model_validate(options),
        }
    )


async def _body(request: Request) -> bytes:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "text/csv":
        raise CsvRequiredError()
    declared = request.headers.get("content-length")
    limit = f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MiB; split it."
    if declared is not None and declared.isdigit() and int(declared) > MAX_FILE_BYTES:
        raise ContentTooLargeError(limit)
    received = bytearray()
    try:
        async for chunk in request.stream():
            received += chunk
            if len(received) > MAX_FILE_BYTES:
                raise ContentTooLargeError(limit)
    except ClientDisconnect:
        raise AppError("The upload was interrupted.") from None
    return bytes(received)


@router.get(
    "/imports/fields",
    response_model=list[ImportFieldOut],
    summary="The fields a CSV column can be mapped to",
)
async def import_fields() -> list[ImportFieldOut]:
    return [
        ImportFieldOut(key=f.key, label=f.label, required=f.required, description=f.description)
        for f in FIELDS
    ]


@router.post(
    "/imports",
    response_model=ImportJobDetailOut,
    status_code=201,
    summary="Upload a CSV (text/csv body): header preview and suggested mapping",
)
async def upload(
    request: Request,
    service: Service,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
) -> ImportJobDetailOut:
    return _detail(await service.upload(filename, await _body(request)))


@router.get("/imports", response_model=list[ImportJobOut], summary="Recent imports (at most 50)")
async def list_imports(service: Service) -> list[ImportJobOut]:
    return [ImportJobOut.model_validate(_summary(job)) for job in await service.recent()]


@router.get(
    "/imports/{import_id}", response_model=ImportJobDetailOut, summary="One import with progress"
)
async def get_import(import_id: uuid.UUID, service: Service) -> ImportJobDetailOut:
    return _detail(await service.get(import_id))


@router.put(
    "/imports/{import_id}/mapping",
    response_model=ImportJobDetailOut,
    summary="Save the column mapping and options (back to uploaded: run the dry run again)",
)
async def set_mapping(
    import_id: uuid.UUID, body: ImportMappingIn, service: Service
) -> ImportJobDetailOut:
    job = await service.set_mapping(import_id, body.mapping, body.options.model_dump())
    return _detail(job)


@router.post(
    "/imports/{import_id}/validate",
    response_model=ImportJobDetailOut,
    status_code=202,
    summary="Run the dry run in the background",
)
async def validate(
    import_id: uuid.UUID,
    service: Service,
    request: Request,
    context: CurrentContext,
    background: BackgroundTasks,
) -> ImportJobDetailOut:
    job = await service.request_validation(import_id)
    # After the commit (the response is sent first); the sweeper covers a lost enqueue.
    background.add_task(enqueue_import, request.app.state.queue, context.organization_id, job.id)
    return _detail(job)


@router.post(
    "/imports/{import_id}/start",
    response_model=ImportJobDetailOut,
    status_code=202,
    summary="Import the dry run's valid rows in the background (all or nothing)",
)
async def start(
    import_id: uuid.UUID,
    service: Service,
    request: Request,
    context: CurrentContext,
    background: BackgroundTasks,
) -> ImportJobDetailOut:
    job = await service.start(import_id)
    background.add_task(enqueue_import, request.app.state.queue, context.organization_id, job.id)
    return _detail(job)


@router.post(
    "/imports/{import_id}/cancel",
    response_model=ImportJobDetailOut,
    summary="Cancel an import (a running import is rolled back)",
)
async def cancel(import_id: uuid.UUID, service: Service) -> ImportJobDetailOut:
    return _detail(await service.cancel(import_id))


def _issue(row: ImportRowError) -> ImportRowIssueOut:
    return ImportRowIssueOut(
        import_id=row.import_job_id,
        row_number=row.row_number,
        kind=row.kind,
        errors=[RowIssueDetail.model_validate(error) for error in row.errors],
        values=row.raw_row,
    )


@router.get(
    "/imports/{import_id}/issues",
    response_model=list[ImportRowIssueOut],
    summary="The dry run's refused and duplicate rows, first 200 by row number",
)
async def list_issues(
    import_id: uuid.UUID, service: Service, kind: Annotated[IssueKind | None, Query()] = None
) -> list[ImportRowIssueOut]:
    return [_issue(row) for row in await service.issues(import_id, kind=kind)]


def _cell(value: str) -> str:
    """CSV/formula injection guard (SECURITY_DESIGN.md §1): what a spreadsheet would evaluate
    starts with ``'``."""
    return "'" + value if value.startswith(_FORMULA_START) else value


@router.get(
    "/imports/{import_id}/errors.csv",
    summary="Every stored row issue as CSV (audit-logged)",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}},
)
async def errors_csv(import_id: uuid.UUID, service: Service) -> Response:
    job, rows = await service.all_issues(import_id)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(["row", "kind", "problems", *job.headers])
    for row in rows:
        problems = "; ".join(f"{e['field']}: {e['message']}" for e in row.errors)
        values = [row.raw_row.get(header, "") for header in job.headers]
        writer.writerow([str(row.row_number), row.kind, *map(_cell, [problems, *values])])
    return Response(
        content="﻿" + buffer.getvalue(),  # a BOM, so spreadsheet programs read UTF-8
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="import-{job.id}-issues.csv"'},
    )
