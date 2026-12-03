"""File storage for attachments (P3-T5; SECURITY_DESIGN.md §1 "Uploads").

``AttachmentStorage`` is the abstraction the API uses; ``LocalDiskStorage`` keeps files under one
directory on a local disk (a Docker volume in Compose, never a directory any web server serves).
An S3-compatible implementation is planned only if hosting needs it (decision D-07).

Rules every implementation keeps:

* **Keys are random and organisation-scoped**: ``<organization uuid>/<48 hex characters>``. A key
  never contains anything the client sent (no file name), so it cannot traverse paths.
* **Staging, then an atomic move.** Upload bytes go to a staging file first. ``promote()`` moves a
  complete, validated file to its key in one ``os.replace``: a key is either absent or holds the
  whole file, never part of one.
* **A key is only served to its own organisation.** ``open()`` and ``delete()`` take the caller's
  organisation and refuse a key of another one, so a wrong database row cannot make storage hand
  out another organisation's file.
"""

import os
import re
import secrets
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import anyio
import anyio.to_thread

from app.core.logging import get_logger

logger = get_logger("app.storage")

# <organization uuid>/<48 lowercase hex>: fits the attachments.storage_key check of migration 0003.
STORAGE_KEY = re.compile(
    r"^(?P<org>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/[0-9a-f]{48}$"
)
STAGING_DIRECTORY = ".staging"  # never a valid key: keys hold no dots
READ_CHUNK_BYTES = 64 * 1024


class StorageError(Exception):
    """Storage refused or failed an operation (never shown to clients in detail)."""


class StoredFileMissingError(StorageError):
    """The key's file does not exist (or does not have the expected size)."""


def new_storage_key(organization_id: uuid.UUID) -> str:
    return f"{organization_id}/{secrets.token_hex(24)}"


def key_organization(key: str) -> uuid.UUID:
    """The organisation a key belongs to; ``StorageError`` for anything that is not a key."""
    match = STORAGE_KEY.fullmatch(key)
    if match is None:
        raise StorageError("malformed storage key")
    return uuid.UUID(match.group("org"))


def check_key(key: str, organization_id: uuid.UUID) -> None:
    """Refuse a malformed key, or a key of another organisation than ``organization_id``."""
    if key_organization(key) != organization_id:
        raise StorageError("the storage key belongs to another organisation")


@dataclass
class StagedFile:
    """An upload being received. Write to it, then ``promote()`` or ``discard()`` it."""

    path: Path
    handle: BinaryIO

    async def write(self, data: bytes) -> None:
        await anyio.to_thread.run_sync(self.handle.write, data)

    async def close(self) -> None:
        def _close() -> None:
            if not self.handle.closed:
                self.handle.flush()
                os.fsync(self.handle.fileno())
                self.handle.close()

        await anyio.to_thread.run_sync(_close)


class AttachmentStorage(ABC):
    @abstractmethod
    async def stage(self) -> StagedFile:
        """A new, empty staging file."""

    @abstractmethod
    async def discard(self, staged: StagedFile) -> None:
        """Remove a staging file (never raises)."""

    @abstractmethod
    async def promote(self, staged: StagedFile, key: str, organization_id: uuid.UUID) -> None:
        """Move a complete staging file to ``key`` atomically. The key must be new."""

    @abstractmethod
    async def delete(self, key: str, organization_id: uuid.UUID) -> None:
        """Remove the file at ``key`` (missing is fine; never raises for a missing file)."""

    @abstractmethod
    async def open(
        self, key: str, organization_id: uuid.UUID, *, expected_size: int
    ) -> AsyncIterator[bytes]:
        """Open the file and return its bytes as chunks. Raises ``StoredFileMissingError`` here
        (before any byte is sent) when the file is missing or its size is not
        ``expected_size``."""


class LocalDiskStorage(AttachmentStorage):
    """Files under ``root``: ``root/<org>/<hex>``; staging files in ``root/.staging``.

    Directories are created with mode 0700 and files with 0600 (owner only). The staging
    directory is on the same filesystem as the keys, so ``os.replace`` is atomic.
    """

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _path(self, key: str, organization_id: uuid.UUID) -> Path:
        check_key(key, organization_id)
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):  # cannot happen for a valid key; kept as a guard
            raise StorageError("storage key resolves outside the storage root")
        return path

    async def stage(self) -> StagedFile:
        def _stage() -> StagedFile:
            directory = self.root / STAGING_DIRECTORY
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = directory / f"{secrets.token_hex(16)}.part"
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            return StagedFile(path=path, handle=os.fdopen(descriptor, "wb"))

        return await anyio.to_thread.run_sync(_stage)

    async def discard(self, staged: StagedFile) -> None:
        def _discard() -> None:
            try:
                if not staged.handle.closed:
                    staged.handle.close()
                staged.path.unlink(missing_ok=True)
            except OSError:
                logger.warning("staging_file_not_removed", path=str(staged.path))

        await anyio.to_thread.run_sync(_discard)

    async def promote(self, staged: StagedFile, key: str, organization_id: uuid.UUID) -> None:
        target = self._path(key, organization_id)
        await staged.close()

        def _promote() -> None:
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if target.exists():  # random keys never collide in practice; never overwrite
                raise StorageError("storage key already in use")
            os.replace(staged.path, target)
            # Make the rename durable before the database row that names it is committed.
            directory = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)

        await anyio.to_thread.run_sync(_promote)

    async def delete(self, key: str, organization_id: uuid.UUID) -> None:
        target = self._path(key, organization_id)
        await anyio.to_thread.run_sync(lambda: target.unlink(missing_ok=True))

    async def open(
        self, key: str, organization_id: uuid.UUID, *, expected_size: int
    ) -> AsyncIterator[bytes]:
        target = self._path(key, organization_id)

        def _open() -> BinaryIO:
            try:
                handle = target.open("rb")
            except FileNotFoundError:
                raise StoredFileMissingError("no file at the storage key") from None
            if os.fstat(handle.fileno()).st_size != expected_size:
                handle.close()
                raise StoredFileMissingError("the stored file has an unexpected size")
            return handle

        return _chunks(await anyio.to_thread.run_sync(_open))


async def _chunks(handle: BinaryIO) -> AsyncIterator[bytes]:
    try:
        while chunk := await anyio.to_thread.run_sync(handle.read, READ_CHUNK_BYTES):
            yield chunk
    finally:
        handle.close()


__all__ = [
    "STORAGE_KEY",
    "AttachmentStorage",
    "LocalDiskStorage",
    "StagedFile",
    "StorageError",
    "StoredFileMissingError",
    "check_key",
    "key_organization",
    "new_storage_key",
]
