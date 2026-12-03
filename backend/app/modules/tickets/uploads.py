"""Request bodies that may carry attachments (P3-T5, D-P3T5-1 to D-P3T5-3).

Ticket creation, customer replies and staff messages accept either

* ``application/json``: the same body as before P3-T5, no files; or
* ``multipart/form-data``: the same fields as form fields, plus up to five ``files`` parts.

The multipart body is parsed **while it streams in** (python-multipart's push parser), so the
limits in ``attachments.py`` stop a request at the first byte that breaks them: nothing is
buffered in memory beyond one text field, and file bytes go straight to a staging file. A body
without its closing boundary is refused: the Next.js proxy cuts bodies over its limit short
without telling the backend, and a cut body must never be taken for a complete one.

Lifecycle of an uploaded file:

1. ``submission()`` (a FastAPI dependency) validates the body and stages each file;
2. the service records ``attachments`` rows in the request's transaction;
3. ``store_attachments()`` moves the staged files to their keys, then commits;
4. if anything fails (validation, the service, the move or the commit), the files moved so far
   are deleted and the transaction rolls back. The dependency removes every staging file when
   the request ends, whatever happened.

A crash between steps 3 and 4 can leave a stored file without a row (never a row without a
file); such orphans are harmless and listed as a known limitation (DATABASE_DESIGN.md §3.2).
"""

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import anyio
from fastapi import Depends, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.storage import AttachmentStorage, StagedFile, new_storage_key
from app.modules.auth.dependencies import SettingsDep
from app.modules.tickets.attachments import (
    MAX_FILES_PER_REQUEST,
    MAX_FILES_TOTAL_BYTES,
    MAX_REQUEST_BYTES,
    AttachmentRejected,
    FileInspector,
    check_extension,
    clean_filename,
    declared_type,
)
from app.modules.tickets.errors import (
    AttachmentsDisabledError,
    AttachmentStorageUnavailableError,
    ContentTooLargeError,
    MalformedUploadError,
    UnsupportedMediaTypeError,
    UploadFieldError,
)

logger = get_logger("app.uploads")

FILES_FIELD = "files"
MAX_TEXT_FIELD_BYTES = 64 * 1024  # 10,000 characters of UTF-8 need at most 40,000 bytes
MAX_PARTS = 16


@dataclass
class UploadedFile:
    """A validated file, staged and not yet stored."""

    filename: str
    content_type: str
    size: int
    sha256: bytes
    staged: StagedFile


@dataclass(frozen=True)
class NewAttachment:
    """What the service records for one stored file."""

    storage_key: str
    filename: str
    content_type: str
    size: int
    sha256: bytes


@dataclass
class Submission[ModelT: BaseModel]:
    data: ModelT
    files: list[UploadedFile] = field(default_factory=list)


def get_storage(request: Request) -> AttachmentStorage:
    storage: AttachmentStorage | None = getattr(request.app.state, "storage", None)
    if storage is None:
        raise AttachmentStorageUnavailableError()
    return storage


# --------------------------------------------------------------------------- JSON bodies


def _validate[ModelT: BaseModel](model: type[ModelT], value: Any, *, as_json: bool) -> ModelT:
    try:
        if as_json:
            return model.model_validate_json(value)
        return model.model_validate(value)
    except ValidationError as error:
        raise RequestValidationError(
            [
                {"type": e["type"], "loc": ("body", *e["loc"]), "msg": e["msg"]}
                for e in error.errors(include_url=False, include_input=False)
            ]
        ) from None


async def _json_body[ModelT: BaseModel](request: Request, model: type[ModelT]) -> ModelT:
    raw = await request.body()
    if not raw:
        raise RequestValidationError(
            [{"type": "missing", "loc": ("body",), "msg": "Field required"}]
        )
    return _validate(model, raw, as_json=True)


# ---------------------------------------------------------------------- multipart bodies


@dataclass
class _Part:
    name: str
    inspector: FileInspector | None = None
    staged: StagedFile | None = None
    filename: str = ""
    text: bytearray = field(default_factory=bytearray)


class _MultipartReader:
    """Push-parses one multipart body; see the module docstring for the rules."""

    def __init__(
        self,
        storage: AttachmentStorage,
        *,
        text_fields: frozenset[str],
        uploads_enabled: bool,
    ) -> None:
        self._storage = storage
        self._text_fields = text_fields
        self._uploads_enabled = uploads_enabled
        self._events: list[tuple[str, Any]] = []
        self._header_field = bytearray()
        self._header_value = bytearray()
        self._headers: dict[str, bytes] = {}
        self._part: _Part | None = None
        self._parts = 0
        self._ended = False
        self.fields: dict[str, str] = {}
        self.files: list[UploadedFile] = []
        self.file_bytes = 0

    # python-multipart calls these synchronously; they only queue events.
    def _queue(self, kind: str, data: Any = None) -> None:
        self._events.append((kind, data))

    def callbacks(self) -> dict[str, Callable[..., None]]:
        def header_field(data: bytes, start: int, end: int) -> None:
            self._header_field += data[start:end]

        def header_value(data: bytes, start: int, end: int) -> None:
            self._header_value += data[start:end]

        def header_end() -> None:
            name = bytes(self._header_field).decode("latin-1").strip().lower()
            self._headers[name] = bytes(self._header_value).strip()
            self._header_field.clear()
            self._header_value.clear()

        def part_begin() -> None:
            self._headers = {}
            self._queue("begin")

        def headers_finished() -> None:
            # Several parts can arrive in one chunk: each event carries its own headers.
            self._queue("headers", self._headers)

        return {
            "on_part_begin": part_begin,
            "on_header_field": header_field,
            "on_header_value": header_value,
            "on_header_end": header_end,
            "on_headers_finished": headers_finished,
            "on_part_data": lambda data, start, end: self._queue("data", bytes(data[start:end])),
            "on_part_end": lambda: self._queue("end_part"),
            "on_end": lambda: self._queue("end"),
        }

    async def handle_events(self) -> None:
        events, self._events = self._events, []
        for kind, data in events:
            if kind == "begin":
                self._parts += 1
                if self._parts > MAX_PARTS:
                    raise MalformedUploadError("The upload has too many parts.")
            elif kind == "headers":
                await self._start_part(data)
            elif kind == "data":
                await self._part_data(data)
            elif kind == "end_part":
                await self._end_part()
            elif kind == "end":
                self._ended = True

    @property
    def ended(self) -> bool:
        return self._ended

    async def _start_part(self, headers: dict[str, bytes]) -> None:
        disposition, params = parse_options_header(headers.get("content-disposition"))
        if disposition != b"form-data" or not params.get(b"name"):
            raise MalformedUploadError("Every part needs Content-Disposition: form-data; name=...")
        name = _utf8(params[b"name"], "a field name")
        if b"filename" not in params:
            if name not in self._text_fields:
                raise UploadFieldError(["body", name], "Unknown field.", "extra_forbidden")
            if name in self.fields:
                raise UploadFieldError(["body", name], "This field is given more than once.")
            self._part = _Part(name=name)
            return
        index = len(self.files)
        if not self._uploads_enabled:
            raise AttachmentsDisabledError()
        if name != FILES_FIELD:
            raise UploadFieldError(["body", name], 'Files must be sent in the "files" field.')
        if index >= MAX_FILES_PER_REQUEST:
            raise UploadFieldError(
                ["body", FILES_FIELD], f"At most {MAX_FILES_PER_REQUEST} files per request."
            )
        loc: list[str | int] = ["body", FILES_FIELD, index]
        try:
            filename = clean_filename(_utf8(params[b"filename"], "a file name"))
            media_type = declared_type(_utf8(headers.get("content-type", b""), "a type"))
            check_extension(filename, media_type)
        except AttachmentRejected as error:
            raise UploadFieldError(loc, error.message) from None
        self._part = _Part(
            name=name,
            filename=filename,
            inspector=FileInspector(media_type),
            staged=await self._storage.stage(),
        )

    async def _part_data(self, data: bytes) -> None:
        part = self._part
        if part is None:  # data before the headers ended: the parser never does this
            raise MalformedUploadError()
        if part.inspector is None:
            part.text += data
            if len(part.text) > MAX_TEXT_FIELD_BYTES:
                raise UploadFieldError(["body", part.name], "This field is too long.")
            return
        assert part.staged is not None  # noqa: S101
        index = len(self.files)
        self.file_bytes += len(data)
        if self.file_bytes > MAX_FILES_TOTAL_BYTES:
            raise ContentTooLargeError(
                "The files of one request can be at most 9 MiB together.",
                loc=["body", FILES_FIELD],
            )
        try:
            part.inspector.feed(data)
        except AttachmentRejected as error:
            if error.too_large:
                raise ContentTooLargeError(
                    error.message, loc=["body", FILES_FIELD, index]
                ) from None
            raise UploadFieldError(["body", FILES_FIELD, index], error.message) from None
        await part.staged.write(data)

    async def _end_part(self) -> None:
        part = self._part
        if part is None:
            raise MalformedUploadError()
        if part.inspector is None:
            self.fields[part.name] = _utf8(bytes(part.text), "a field", loc=["body", part.name])
            self._part = None
            return
        assert part.staged is not None  # noqa: S101
        index = len(self.files)
        try:
            digest = part.inspector.finish()
        except AttachmentRejected as error:
            raise UploadFieldError(["body", FILES_FIELD, index], error.message) from None
        await part.staged.close()
        self.files.append(
            UploadedFile(
                filename=part.filename,
                content_type=part.inspector.media_type,
                size=part.inspector.size,
                sha256=digest,
                staged=part.staged,
            )
        )
        self._part = None  # only now: until here discard_all() must still see its staging file

    async def discard_all(self) -> None:
        staged = [file.staged for file in self.files]
        if self._part is not None and self._part.staged is not None:
            staged.append(self._part.staged)
        for item in staged:
            await self._storage.discard(item)


def _utf8(value: bytes, what: str, *, loc: list[str | int] | None = None) -> str:
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        if loc is not None:
            raise UploadFieldError(loc, "Must be UTF-8 text.") from None
        raise MalformedUploadError(f"The upload has {what} that is not UTF-8.") from None


async def read_multipart(
    request: Request,
    storage: AttachmentStorage,
    *,
    text_fields: frozenset[str],
    uploads_enabled: bool,
) -> tuple[dict[str, str], list[UploadedFile]]:
    """The text fields and staged files of a multipart body (staging files removed on error)."""
    _, params = parse_options_header(request.headers.get("content-type"))
    boundary = params.get(b"boundary")
    if not boundary:
        raise MalformedUploadError("A multipart body needs a boundary.")
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_REQUEST_BYTES:
        raise ContentTooLargeError("The request can be at most 9.5 MiB.")  # before reading it

    reader = _MultipartReader(storage, text_fields=text_fields, uploads_enabled=uploads_enabled)
    try:
        parser = MultipartParser(boundary, reader.callbacks())  # type: ignore[arg-type]
    except Exception:  # an over-long boundary
        raise MalformedUploadError("The multipart boundary is invalid.") from None
    received = 0
    try:
        async for chunk in request.stream():
            received += len(chunk)
            if received > MAX_REQUEST_BYTES:
                raise ContentTooLargeError("The request can be at most 9.5 MiB.")
            try:
                parser.write(chunk)
            except MultipartParseError:
                raise MalformedUploadError() from None
            await reader.handle_events()
            if reader.ended:
                break
        parser.finalize()
        if not reader.ended:
            raise MalformedUploadError("The upload is incomplete (no closing boundary).")
    except BaseException:
        with anyio.CancelScope(shield=True):
            await reader.discard_all()
        raise
    return reader.fields, reader.files


# ------------------------------------------------------------------------ the dependency


def submission[ModelT: BaseModel](
    model: type[ModelT],
) -> Callable[..., AsyncIterator[Submission[ModelT]]]:
    """A dependency that yields ``Submission[model]`` from a JSON or multipart body.

    Every staging file is removed when the request ends (stored files were already moved away,
    so only abandoned ones are left to remove).
    """
    text_fields = frozenset(model.model_fields)

    async def dependency(
        request: Request, settings: SettingsDep
    ) -> AsyncIterator[Submission[ModelT]]:
        media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if media_type == "multipart/form-data":
            storage = get_storage(request)
            fields, files = await read_multipart(
                request,
                storage,
                text_fields=text_fields,
                uploads_enabled=settings.attachments_enabled,
            )
            try:
                result = Submission(_validate(model, fields, as_json=False), files)
                yield result
            finally:
                with anyio.CancelScope(shield=True):
                    for file in files:
                        await storage.discard(file.staged)
            return
        if media_type and media_type != "application/json" and not media_type.endswith("+json"):
            raise UnsupportedMediaTypeError()
        yield Submission(await _json_body(request, model))

    dependency.__name__ = f"{model.__name__.lower()}_submission"
    return dependency


def body_of[ModelT: BaseModel](model: type[ModelT]) -> Any:
    """``Annotated[Submission[model], body_of(model)]`` in a route signature."""
    return Depends(submission(model))


@asynccontextmanager
async def store_attachments(
    session: AsyncSession,
    storage: AttachmentStorage | None,
    organization_id: uuid.UUID,
    files: list[UploadedFile],
) -> AsyncIterator[list[NewAttachment]]:
    """Plan a key per file, let the caller record the rows, then store the files and commit.

    Without files this only yields an empty list (the request's own commit applies). With
    files, the files are moved into place before the commit; if the move or the commit fails,
    every file moved so far is deleted again, so no file outlives a rolled-back row.
    """
    if not files:
        yield []
        return
    assert storage is not None  # noqa: S101 - files exist only when storage does
    planned = [(file, new_storage_key(organization_id)) for file in files]
    yield [
        NewAttachment(key, file.filename, file.content_type, file.size, file.sha256)
        for file, key in planned
    ]
    stored: list[str] = []
    try:
        for file, key in planned:
            await storage.promote(file.staged, key, organization_id)
            stored.append(key)
        await session.commit()
    except BaseException:
        with anyio.CancelScope(shield=True):
            for key in stored:
                try:
                    await storage.delete(key, organization_id)
                except Exception:
                    logger.exception("attachment_cleanup_failed", storage_key=key)
        raise


__all__ = [
    "FILES_FIELD",
    "NewAttachment",
    "Submission",
    "UploadedFile",
    "body_of",
    "get_storage",
    "openapi_body",
    "read_multipart",
    "store_attachments",
    "submission",
]


def openapi_body(model: type[BaseModel]) -> dict[str, Any]:
    """``openapi_extra`` documenting a ``submission(model)`` body: JSON, or the same fields as
    multipart form fields plus ``files``."""
    schema = model.model_json_schema()
    multipart = {
        "type": "object",
        "title": f"{model.__name__}WithFiles",
        "properties": {
            **schema["properties"],
            FILES_FIELD: {
                "type": "array",
                "items": {"type": "string", "format": "binary"},
                "maxItems": MAX_FILES_PER_REQUEST,
                "description": "PNG, JPEG, PDF or UTF-8 .txt files: up to 5, each 1 byte to "
                "5 MiB, 9 MiB together; the whole request at most 9.5 MiB.",
            },
        },
        "required": schema.get("required", []),
        "additionalProperties": False,
    }
    return {
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": schema},
                "multipart/form-data": {"schema": multipart},
            },
        }
    }
