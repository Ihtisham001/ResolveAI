"""P3-T5 attachment rules without a database: names, types, signatures, text, sizes, storage.

The HTTP behaviour (limits per request, cleanup, downloads, permissions) is tested against the
real stack in tests/integration/test_ticket_attachments.py and security/test_attachment_access.py.
"""

import os
import stat
import uuid
from pathlib import Path

import anyio
import pytest

from app.core.storage import (
    LocalDiskStorage,
    StorageError,
    StoredFileMissingError,
    check_key,
    key_organization,
    new_storage_key,
)
from app.modules.tickets.attachments import (
    MAX_FILE_BYTES,
    MAX_FILES_TOTAL_BYTES,
    MAX_REQUEST_BYTES,
    PROXY_MAX_BODY_BYTES,
    AttachmentRejected,
    FileInspector,
    check_extension,
    clean_filename,
    declared_type,
)
from app.modules.tickets.router import _content_disposition

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + bytes(20)
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + bytes(20)
PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\n"
TEXT = "Order 1234 failed at 10:42. Café ☕\n".encode()
EXE = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff" + bytes(20)

VALID = {"image/png": PNG, "image/jpeg": JPEG, "application/pdf": PDF, "text/plain": TEXT}


def inspect(media_type: str, data: bytes, *, chunk: int = 7) -> FileInspector:
    inspector = FileInspector(media_type)
    for start in range(0, len(data), chunk):
        inspector.feed(data[start : start + chunk])
    inspector.finish()
    return inspector


# ----------------------------------------------------------------------------- limits


def test_the_limits_stay_below_the_measured_proxy_limit_with_headroom() -> None:
    assert MAX_FILE_BYTES == 5 * 1024 * 1024
    assert MAX_FILE_BYTES < MAX_FILES_TOTAL_BYTES < MAX_REQUEST_BYTES < PROXY_MAX_BODY_BYTES
    # Room for the text fields (description up to 40,000 bytes of UTF-8) and multipart framing.
    assert MAX_REQUEST_BYTES - MAX_FILES_TOTAL_BYTES >= 512 * 1024
    assert PROXY_MAX_BODY_BYTES - MAX_REQUEST_BYTES >= 512 * 1024


# ----------------------------------------------------------------------- content checks


@pytest.mark.parametrize("media_type", sorted(VALID))
@pytest.mark.parametrize("chunk", [1, 3, 4096])
def test_every_accepted_type_passes_in_any_chunking(media_type: str, chunk: int) -> None:
    inspector = inspect(media_type, VALID[media_type], chunk=chunk)
    assert inspector.size == len(VALID[media_type])


@pytest.mark.parametrize(
    ("declared", "content"),
    [
        ("image/png", JPEG),
        ("image/png", PDF),
        ("image/png", TEXT),
        ("image/jpeg", PNG),
        ("application/pdf", PNG),
        ("application/pdf", b"%PDX-1.7 not a pdf"),
        ("text/plain", PDF),  # a PDF calling itself text
        ("image/png", EXE),  # a Windows executable calling itself an image
        ("application/pdf", EXE),
        ("image/png", b"\x89PNG"),  # shorter than the signature
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_content_that_is_not_the_declared_type_is_rejected(declared: str, content: bytes) -> None:
    with pytest.raises(AttachmentRejected, match="content is not"):
        inspect(declared, content)


def test_a_wrong_signature_is_rejected_on_the_first_chunk() -> None:
    inspector = FileInspector("image/png")
    with pytest.raises(AttachmentRejected):
        inspector.feed(b"MZ")  # the rest of the file is never needed


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"caf\xe9 latin-1", "UTF-8"),
        (b"ok\xff", "UTF-8"),
        (b"\xe2\x98", "UTF-8"),  # a character cut off at the end of the file
        (b"line one\x00line two", "NUL"),
        (EXE, "NUL|UTF-8"),
    ],
)
def test_text_must_be_utf8_without_nul(content: bytes, message: str) -> None:
    with pytest.raises(AttachmentRejected, match=message):
        inspect("text/plain", content)


def test_a_utf8_character_split_across_chunks_is_fine() -> None:
    inspect("text/plain", "☕☕☕".encode(), chunk=1)


def test_empty_files_are_rejected() -> None:
    with pytest.raises(AttachmentRejected, match="Empty"):
        FileInspector("text/plain").finish()


def test_size_is_enforced_while_streaming() -> None:
    inspector = FileInspector("text/plain")
    inspector.feed(b"a" * MAX_FILE_BYTES)  # exactly the limit is fine
    with pytest.raises(AttachmentRejected) as raised:
        inspector.feed(b"a")
    assert raised.value.too_large


def test_the_hash_is_the_sha256_of_the_content() -> None:
    import hashlib

    inspector = FileInspector("application/pdf")
    inspector.feed(PDF)
    assert inspector.finish() == hashlib.sha256(PDF).digest()


# ------------------------------------------------------------------- types and extensions


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("image/png", "image/png"),
        ("IMAGE/JPEG", "image/jpeg"),
        ("text/plain; charset=utf-8", "text/plain"),
        (" application/pdf ", "application/pdf"),
    ],
)
def test_declared_types_are_normalised(header: str, expected: str) -> None:
    assert declared_type(header) == expected


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "application/octet-stream",
        "application/x-msdownload",
        "image/gif",
        "image/svg+xml",
        "text/html",
        "image/jpg",
    ],
)
def test_other_types_are_rejected(header: str | None) -> None:
    with pytest.raises(AttachmentRejected, match="Only PNG, JPEG, PDF"):
        declared_type(header)


@pytest.mark.parametrize(
    ("name", "media_type"),
    [
        ("screen.png", "image/png"),
        ("SCREEN.PNG", "image/png"),
        ("photo.jpg", "image/jpeg"),
        ("photo.jpeg", "image/jpeg"),
        ("invoice.pdf", "application/pdf"),
        ("log.txt", "text/plain"),
    ],
)
def test_matching_extensions_pass(name: str, media_type: str) -> None:
    check_extension(name, media_type)


@pytest.mark.parametrize(
    ("name", "media_type"),
    [
        ("evil.exe", "image/png"),
        ("photo.png.exe", "image/png"),
        ("photo.jpg", "image/png"),
        ("notes.txt", "application/pdf"),
        ("page.html", "text/plain"),
        ("noextension", "text/plain"),
    ],
)
def test_mismatched_extensions_are_rejected(name: str, media_type: str) -> None:
    with pytest.raises(AttachmentRejected, match="must have a"):
        check_extension(name, media_type)


# ----------------------------------------------------------------------------- file names


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("report.pdf", "report.pdf"),
        ("  spaced name.txt  ", "spaced name.txt"),
        ("Café menu.pdf", "Café menu.pdf"),
        ("Cafe\u0301.txt", "Café.txt"),  # NFC: e + combining accent becomes é
        ("日本語.png", "日本語.png"),
        ("a" * 251 + ".txt", "a" * 251 + ".txt"),
    ],
)
def test_ordinary_names_are_kept(raw: str, expected: str) -> None:
    assert clean_filename(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "../../etc/passwd.txt",
        "..\\..\\boot.ini.txt",
        "folder/report.pdf",
        "C:\\Users\\me\\report.pdf",
        "C:report.pdf",
        "..",
        "a..b.txt",
        ".hidden.txt",
        "line\nbreak.txt",
        "tab\tname.txt",
        "nul\x00byte.txt",
        "bell\x07.txt",
        "evil\u202etxt.exe",  # right-to-left override: shows as "evilexe.txt"
        "zero\u200bwidth.txt",
        "line\u2028sep.txt",
        'quote".txt',
        "star*.txt",
        "pipe|.txt",
        "a" * 252 + ".txt",
    ],
    ids=repr,
)
def test_dangerous_names_are_rejected(raw: str) -> None:
    with pytest.raises(AttachmentRejected):
        clean_filename(raw)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("report.pdf", "attachment; filename=\"report.pdf\"; filename*=UTF-8''report.pdf"),
        (
            "Café ☕.txt",
            "attachment; filename=\"Caf_ _.txt\"; filename*=UTF-8''Caf%C3%A9%20%E2%98%95.txt",
        ),
        ("50%;off.txt", "attachment; filename=\"50__off.txt\"; filename*=UTF-8''50%25%3Boff.txt"),
    ],
)
def test_content_disposition_always_forces_a_download(name: str, expected: str) -> None:
    value = _content_disposition(name)
    assert value == expected
    assert value.isascii()


# -------------------------------------------------------------------------------- storage


def test_keys_are_random_and_scoped_to_their_organisation() -> None:
    org = uuid.uuid4()
    keys = {new_storage_key(org) for _ in range(100)}
    assert len(keys) == 100
    for key in keys:
        assert key_organization(key) == org
        check_key(key, org)
        with pytest.raises(StorageError):
            check_key(key, uuid.uuid4())


@pytest.mark.parametrize(
    "key",
    [
        "../etc/passwd",
        "probe/abc",
        f"{uuid.uuid4()}/../../{'a' * 48}",
        f"{uuid.uuid4()}/{'A' * 48}",
        f"{uuid.uuid4()}/{'a' * 47}",
        f"/{uuid.uuid4()}/{'a' * 48}",
        f"{uuid.uuid4()}/{'a' * 48}/x",
        f"{str(uuid.uuid4()).upper()}/{'a' * 48}",
    ],
)
def test_anything_but_a_well_formed_key_is_refused(key: str) -> None:
    with pytest.raises(StorageError):
        key_organization(key)


def _files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file())


async def _read(storage: LocalDiskStorage, key: str, org: uuid.UUID, size: int) -> bytes:
    chunks = await storage.open(key, org, expected_size=size)
    return b"".join([chunk async for chunk in chunks])


def test_a_staged_file_is_moved_into_place_whole_with_owner_only_permissions(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        storage = LocalDiskStorage(tmp_path)
        org = uuid.uuid4()
        staged = await storage.stage()
        await staged.write(b"hello ")
        await staged.write(b"world")
        key = new_storage_key(org)
        assert _files(tmp_path) == [staged.path]  # only the staging file so far
        await storage.promote(staged, key, org)
        stored = tmp_path / key
        assert _files(tmp_path) == [stored]  # the staging file was moved, not copied
        assert stat.S_IMODE(stored.stat().st_mode) == 0o600
        assert stat.S_IMODE(stored.parent.stat().st_mode) == 0o700
        assert await _read(storage, key, org, 11) == b"hello world"

    anyio.run(scenario)


def test_storage_never_serves_or_deletes_another_organisations_key(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = LocalDiskStorage(tmp_path)
        owner, other = uuid.uuid4(), uuid.uuid4()
        staged = await storage.stage()
        await staged.write(b"secret")
        key = new_storage_key(owner)
        with pytest.raises(StorageError):
            await storage.promote(staged, key, other)
        await storage.promote(staged, key, owner)
        with pytest.raises(StorageError):
            await storage.open(key, other, expected_size=6)
        with pytest.raises(StorageError):
            await storage.delete(key, other)
        assert await _read(storage, key, owner, 6) == b"secret"  # positive control

    anyio.run(scenario)


def test_a_missing_or_resized_file_is_refused_before_any_byte(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = LocalDiskStorage(tmp_path)
        org = uuid.uuid4()
        with pytest.raises(StoredFileMissingError):
            await storage.open(new_storage_key(org), org, expected_size=1)
        staged = await storage.stage()
        await staged.write(b"12345")
        key = new_storage_key(org)
        await storage.promote(staged, key, org)
        with pytest.raises(StoredFileMissingError):
            await storage.open(key, org, expected_size=4)

    anyio.run(scenario)


def test_an_existing_key_is_never_overwritten(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = LocalDiskStorage(tmp_path)
        org = uuid.uuid4()
        key = new_storage_key(org)
        first = await storage.stage()
        await first.write(b"first")
        await storage.promote(first, key, org)
        second = await storage.stage()
        await second.write(b"second")
        with pytest.raises(StorageError, match="already in use"):
            await storage.promote(second, key, org)
        assert await _read(storage, key, org, 5) == b"first"
        await storage.discard(second)
        assert _files(tmp_path) == [tmp_path / key]

    anyio.run(scenario)


def test_discard_and_delete_remove_files_and_tolerate_missing_ones(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = LocalDiskStorage(tmp_path)
        org = uuid.uuid4()
        staged = await storage.stage()
        await staged.write(b"x")
        await storage.discard(staged)
        await storage.discard(staged)  # twice is fine
        kept = await storage.stage()
        await kept.write(b"y")
        key = new_storage_key(org)
        await storage.promote(kept, key, org)
        await storage.delete(key, org)
        await storage.delete(key, org)
        assert _files(tmp_path) == []

    anyio.run(scenario)


def test_staging_lives_on_the_storage_volume(tmp_path: Path) -> None:
    async def scenario() -> None:
        staged = await LocalDiskStorage(tmp_path).stage()
        assert staged.path.parent == tmp_path / ".staging"
        assert os.stat(staged.path.parent).st_dev == os.stat(tmp_path).st_dev
        await LocalDiskStorage(tmp_path).discard(staged)

    anyio.run(scenario)
