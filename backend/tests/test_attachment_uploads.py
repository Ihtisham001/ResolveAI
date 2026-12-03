"""P3-T5 streaming multipart reader (``uploads.read_multipart``) without a database.

A fake ASGI ``receive`` counts how much of the body the reader asked for, so these tests prove
that limits stop a request *while it streams* (the rest is never read), and that no staging
file survives a rejected request.
"""

import uuid
from pathlib import Path
from typing import Any

import anyio
import pytest
from starlette.requests import Request

from app.core.errors import AppError
from app.core.storage import LocalDiskStorage
from app.modules.tickets import uploads
from app.modules.tickets.attachments import (
    MAX_FILE_BYTES,
    MAX_FILES_TOTAL_BYTES,
    MAX_REQUEST_BYTES,
)
from app.modules.tickets.errors import (
    AttachmentsDisabledError,
    ContentTooLargeError,
    MalformedUploadError,
    UploadFieldError,
)
from app.modules.tickets.uploads import UploadedFile, read_multipart

BOUNDARY = "resolveai-test-boundary"
FIELDS = frozenset({"subject", "description", "category_id"})
CHUNK = 64 * 1024


def field_part(name: str, value: str) -> bytes:
    return (
        f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
    ).encode()


def file_part(filename: str, content: bytes, media_type: str = "text/plain") -> bytes:
    head = (
        f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="files"; filename="{filename}"\r\n'
        f"Content-Type: {media_type}\r\n\r\n"
    ).encode()
    return head + content + b"\r\n"


def closing() -> bytes:
    return f"--{BOUNDARY}--\r\n".encode()


class CountingBody:
    """An ASGI receive() that hands out ``body`` in chunks and counts what was taken."""

    def __init__(self, body: bytes, chunk: int = CHUNK) -> None:
        self.chunks = [body[i : i + chunk] for i in range(0, len(body), chunk)] or [b""]
        self.taken = 0

    async def __call__(self) -> dict[str, Any]:
        index = self.taken
        self.taken += 1
        return {
            "type": "http.request",
            "body": self.chunks[index],
            "more_body": index + 1 < len(self.chunks),
        }

    @property
    def bytes_taken(self) -> int:
        return sum(len(chunk) for chunk in self.chunks[: self.taken])


def request_for(body: CountingBody, *, length: int | None) -> Request:
    headers = [(b"content-type", f"multipart/form-data; boundary={BOUNDARY}".encode())]
    if length is not None:
        headers.append((b"content-length", str(length).encode()))
    scope = {"type": "http", "method": "POST", "path": "/", "headers": headers, "query_string": b""}
    return Request(scope, body)


@pytest.fixture
def storage(tmp_path: Path) -> LocalDiskStorage:
    return LocalDiskStorage(tmp_path)


def leftovers(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()]


def read(
    storage: LocalDiskStorage,
    raw: bytes,
    *,
    enabled: bool = True,
    send_length: bool = True,
    chunk: int = CHUNK,
) -> tuple[dict[str, str], list[UploadedFile], CountingBody]:
    body = CountingBody(raw, chunk)
    request = request_for(body, length=len(raw) if send_length else None)

    async def run() -> tuple[dict[str, str], list[UploadedFile]]:
        return await read_multipart(request, storage, text_fields=FIELDS, uploads_enabled=enabled)

    fields, files = anyio.run(run)
    return fields, files, body


def rejected(
    storage: LocalDiskStorage, raw: bytes, error: type[AppError], **kwargs: Any
) -> tuple[AppError, CountingBody]:
    body = CountingBody(raw, kwargs.pop("chunk", CHUNK))
    request = request_for(body, length=None if kwargs.pop("no_length", False) else len(raw))

    async def run() -> None:
        await read_multipart(
            request, storage, text_fields=FIELDS, uploads_enabled=kwargs.get("enabled", True)
        )

    with pytest.raises(error) as raised:
        anyio.run(run)
    assert leftovers(storage.root) == [], "a staging file survived the rejected request"
    return raised.value, body


# -------------------------------------------------------------------------------- success


def test_fields_and_files_are_read_and_staged(storage: LocalDiskStorage) -> None:
    raw = (
        field_part("subject", "Café order")
        + file_part("a.txt", b"first file")
        + file_part("b.txt", "second ☕".encode())
        + closing()
    )
    fields, files, _ = read(storage, raw, chunk=5)  # tiny chunks split every boundary
    assert fields == {"subject": "Café order"}
    assert [(f.filename, f.content_type, f.size) for f in files] == [
        ("a.txt", "text/plain", 10),
        ("b.txt", "text/plain", len("second ☕".encode())),
    ]
    assert [f.staged.path.read_bytes() for f in files] == [b"first file", "second ☕".encode()]


# ------------------------------------------------------------------ limits stop the stream


def test_a_declared_length_over_the_limit_is_refused_before_reading(
    storage: LocalDiskStorage,
) -> None:
    raw = file_part("big.txt", b"a" * MAX_REQUEST_BYTES) + closing()
    error, body = rejected(storage, raw, ContentTooLargeError)
    assert body.taken == 0
    assert "9.5 MiB" in error.detail


def test_an_undeclared_length_is_counted_and_stopped_at_the_request_limit(
    storage: LocalDiskStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A backstop: with the real limits the file and field limits always trip first (5 files of
    9 MiB plus three 64 KiB fields stay under 9.5 MiB), so the counter is tested with a lower
    request limit."""
    monkeypatch.setattr(uploads, "MAX_REQUEST_BYTES", 4 * CHUNK)
    raw = b"".join(file_part(f"{i}.txt", b"a" * CHUNK) for i in range(5)) + closing()
    error, body = rejected(storage, raw, ContentTooLargeError, no_length=True)
    assert 4 * CHUNK < body.bytes_taken <= 5 * CHUNK < len(raw)
    assert "9.5 MiB" in error.detail


def test_files_without_a_declared_length_are_stopped_while_streaming(
    storage: LocalDiskStorage,
) -> None:
    content = b"a" * (MAX_FILE_BYTES - 100 * 1024)  # each file is fine, three are not
    raw = b"".join(file_part(f"{i}.txt", content) for i in range(3)) + closing()
    _, body = rejected(storage, raw, ContentTooLargeError, no_length=True)
    assert body.bytes_taken <= MAX_FILES_TOTAL_BYTES + 2 * CHUNK < len(raw)


def test_an_oversized_file_stops_the_stream_just_past_five_mib(
    storage: LocalDiskStorage,
) -> None:
    raw = file_part("huge.txt", b"a" * (MAX_FILE_BYTES + 3 * CHUNK)) + closing()
    error, body = rejected(storage, raw, ContentTooLargeError)
    assert body.bytes_taken <= MAX_FILE_BYTES + 2 * CHUNK < len(raw)
    assert error.errors == [{"loc": ["body", "files", 0], "msg": error.detail,
                             "type": "too_large"}]  # fmt: skip


def test_files_over_nine_mib_together_are_refused(storage: LocalDiskStorage) -> None:
    raw = (
        file_part("a.txt", b"a" * MAX_FILE_BYTES)
        + file_part("b.txt", b"b" * (4 * 1024 * 1024 + 1))  # 9 MiB + 1 byte together
        + closing()
    )
    assert len(raw) < MAX_REQUEST_BYTES  # the request itself is within its limit
    error, _ = rejected(storage, raw, ContentTooLargeError)
    assert "9 MiB together" in error.detail


def test_a_wrong_signature_stops_the_stream_at_the_first_chunk(
    storage: LocalDiskStorage,
) -> None:
    raw = file_part("photo.png", b"MZ" + b"\x00" * (3 * 1024 * 1024), "image/png") + closing()
    _, body = rejected(storage, raw, UploadFieldError)
    assert body.taken == 1


def test_a_sixth_file_is_refused(storage: LocalDiskStorage) -> None:
    raw = b"".join(file_part(f"{i}.txt", b"x") for i in range(6)) + closing()
    error, _ = rejected(storage, raw, UploadFieldError)
    assert error.errors == [
        {"loc": ["body", "files"], "msg": "At most 5 files per request.", "type": "value_error"}
    ]


def test_five_files_are_fine(storage: LocalDiskStorage) -> None:
    raw = b"".join(file_part(f"{i}.txt", b"x") for i in range(5)) + closing()
    _, files, _ = read(storage, raw)
    assert len(files) == 5


# ----------------------------------------------------------------------- malformed bodies


@pytest.mark.parametrize(
    "raw",
    [
        file_part("cut.txt", b"the proxy cut this body short"),  # no closing boundary
        field_part("subject", "Hello there"),
        b"",
        b"not multipart at all",
    ],
    ids=["no-closing-boundary-after-file", "no-closing-boundary-after-field", "empty", "garbage"],
)
def test_an_incomplete_body_is_never_taken_for_a_complete_one(
    storage: LocalDiskStorage, raw: bytes
) -> None:
    rejected(storage, raw, MalformedUploadError)


def test_a_part_without_form_data_disposition_is_refused(storage: LocalDiskStorage) -> None:
    raw = f"--{BOUNDARY}\r\nContent-Type: text/plain\r\n\r\nx\r\n".encode() + closing()
    rejected(storage, raw, MalformedUploadError)


@pytest.mark.parametrize(
    ("raw", "loc"),
    [
        (field_part("organization_id", str(uuid.uuid4())) + closing(), ["body", "organization_id"]),
        (field_part("subject", "a") + field_part("subject", "b") + closing(), ["body", "subject"]),
        (field_part("subject", "x" * (64 * 1024 + 1)) + closing(), ["body", "subject"]),
        (
            f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="subject"\r\n\r\n'.encode()
            + b"\xff\xfe"
            + b"\r\n"
            + closing(),
            ["body", "subject"],
        ),
        (
            file_part("x.txt", b"x").replace(b'name="files"', b'name="upload"') + closing(),
            ["body", "upload"],
        ),
    ],
    ids=[
        "unknown-field",
        "duplicate-field",
        "field-too-long",
        "field-not-utf8",
        "wrong-file-field",
    ],
)
def test_bad_fields_are_validation_errors(
    storage: LocalDiskStorage, raw: bytes, loc: list[str]
) -> None:
    error, _ = rejected(storage, raw, UploadFieldError)
    assert error.errors is not None and error.errors[0]["loc"] == loc


@pytest.mark.parametrize(
    ("filename", "media_type", "content"),
    [
        ("../../etc/passwd.txt", "text/plain", b"x"),
        ("evil.exe", "application/x-msdownload", b"MZ\x90\x00"),
        ("evil.exe", "image/png", b"\x89PNG\r\n\x1a\n"),
        ("photo.png", "image/png", b"MZ\x90\x00"),
        ("doc.txt", "text/plain", b"%PDF-1.7"),
        ("notes.txt", "text/plain", b"a\x00b"),
        ("notes.txt", "text/plain", b"caf\xe9"),
        ("empty.txt", "text/plain", b""),
        ("anim.gif", "image/gif", b"GIF89a"),
    ],
)
def test_a_bad_file_is_rejected_and_nothing_is_left_behind(
    storage: LocalDiskStorage, filename: str, media_type: str, content: bytes
) -> None:
    raw = file_part("ok.txt", b"fine") + file_part(filename, content, media_type) + closing()
    error, _ = rejected(storage, raw, UploadFieldError)
    assert error.errors is not None and error.errors[0]["loc"] == ["body", "files", 1]


# ------------------------------------------------------------------------- feature switch


def test_disabled_uploads_refuse_the_first_file_before_its_bytes(
    storage: LocalDiskStorage,
) -> None:
    raw = field_part("subject", "Hello") + file_part("a.txt", b"a" * (2 * CHUNK)) + closing()
    _, body = rejected(storage, raw, AttachmentsDisabledError, enabled=False)
    assert body.taken == 1


def test_disabled_uploads_still_accept_a_multipart_body_without_files(
    storage: LocalDiskStorage,
) -> None:
    raw = field_part("subject", "Hello") + closing()
    fields, files, _ = read(storage, raw, enabled=False)
    assert (fields, files) == ({"subject": "Hello"}, [])
