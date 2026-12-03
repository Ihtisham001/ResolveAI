"""Attachment rules (P3-T5; FR-2.7; SECURITY_DESIGN.md §1 "Uploads"): limits, accepted types,
file names and content checks. Pure functions and a streaming inspector, no I/O.

Accepted files (D-P3T5-2):

* PNG, JPEG, PDF and plain text only. The part's declared ``Content-Type``, the file name's
  extension and the file's **signature** (its first bytes) must all name the same type.
  Text must be valid UTF-8 without NUL bytes and must not start with another type's signature.
* 1 byte to 5 MiB per file, at most 5 files and 9 MiB of files per request, and at most
  9.5 MiB for the whole request body. The Next.js proxy forwards at most 10 MiB
  (``experimental.proxyClientMaxBodySize``, measured 2026-12-04) and silently cuts anything
  longer, so the backend's limit stays below it with room for the other fields and the
  multipart framing.

Files are not virus scanned (D-P3T5-4): the residual risk and mitigations are in
SECURITY_DESIGN.md §1.
"""

import codecs
import hashlib
import unicodedata

from app.modules.tickets.models import ATTACHMENT_CONTENT_TYPES, MAX_ATTACHMENT_BYTES

MAX_FILES_PER_REQUEST = 5
MAX_FILE_BYTES = MAX_ATTACHMENT_BYTES  # 5 MiB (5,242,880), also a database check
MAX_FILES_TOTAL_BYTES = 9 * 1024 * 1024  # 9,437,184
MAX_REQUEST_BYTES = 9 * 1024 * 1024 + 512 * 1024  # 9,961,472: the whole multipart body
PROXY_MAX_BODY_BYTES = 10 * 1024 * 1024  # Next.js proxy default; documented, not enforced here
MAX_FILENAME_CHARS = 255

# Declared type -> accepted extensions (lower case).
EXTENSIONS: dict[str, tuple[str, ...]] = {
    "image/png": (".png",),
    "image/jpeg": (".jpg", ".jpeg"),
    "application/pdf": (".pdf",),
    "text/plain": (".txt",),
}
assert set(EXTENSIONS) == set(ATTACHMENT_CONTENT_TYPES)  # noqa: S101 - one list of types

# Binary signatures. Text has none; it is checked by decoding instead.
SIGNATURES: dict[str, bytes] = {
    "image/png": b"\x89PNG\r\n\x1a\n",
    "image/jpeg": b"\xff\xd8\xff",
    "application/pdf": b"%PDF-",
}
SNIFF_BYTES = max(len(signature) for signature in SIGNATURES.values())

# Characters never accepted in a file name: path separators, the Windows drive/stream
# separator, and the characters Windows forbids.
_FORBIDDEN_NAME_CHARACTERS = frozenset('/\\:*?"<>|')
# Control (Cc), format (Cf: bidirectional overrides, zero-width), surrogate (Cs), private use
# (Co) and line/paragraph separators (Zl, Zp).
_FORBIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Zl", "Zp"})


class AttachmentRejected(Exception):  # noqa: N818 - a validation outcome, not a failure
    """A file the API does not accept. ``message`` is safe to show to the client."""

    def __init__(self, message: str, *, too_large: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.too_large = too_large


def declared_type(value: str | None) -> str:
    """The media type of a part's Content-Type header, lower case, without parameters."""
    media_type = (value or "").split(";", 1)[0].strip().lower()
    if media_type not in EXTENSIONS:
        raise AttachmentRejected("Only PNG, JPEG, PDF and plain text (.txt) files are accepted.")
    return media_type


def clean_filename(raw: str) -> str:
    """The file name as stored and shown: NFC-normalised and trimmed.

    Names with a path, control or formatting characters (including bidirectional overrides
    used to disguise extensions), characters Windows forbids, a leading dot, ``..``, or more
    than 255 characters are rejected rather than rewritten, so the stored name is exactly what
    the user chose. Storage never uses the name (keys are random).
    """
    name = unicodedata.normalize("NFC", raw).strip()
    if not name:
        raise AttachmentRejected("Every file needs a name.")
    if len(name) > MAX_FILENAME_CHARS:
        raise AttachmentRejected("File names can be at most 255 characters long.")
    if any(character in _FORBIDDEN_NAME_CHARACTERS for character in name) or any(
        unicodedata.category(character) in _FORBIDDEN_CATEGORIES for character in name
    ):
        raise AttachmentRejected(
            'File names cannot contain paths, control characters or any of / \\ : * ? " < > |.'
        )
    if name.startswith(".") or ".." in name:
        raise AttachmentRejected("File names cannot start with a dot or contain '..'.")
    return name


def check_extension(filename: str, media_type: str) -> None:
    lower = filename.lower()
    if not any(
        lower.endswith(extension) and len(lower) > len(extension)
        for extension in EXTENSIONS[media_type]
    ):
        expected = " or ".join(EXTENSIONS[media_type])
        raise AttachmentRejected(f"A {media_type} file must have a {expected} name.")


class FileInspector:
    """Checks one file while it streams in: size, signature, text encoding; hashes it.

    ``feed()`` raises ``AttachmentRejected`` as soon as a chunk breaks a rule, so an oversized
    or mislabelled file is refused without reading the rest of it. ``finish()`` runs the checks
    that need the whole file.
    """

    def __init__(self, media_type: str, *, max_bytes: int = MAX_FILE_BYTES) -> None:
        self.media_type = media_type
        self.max_bytes = max_bytes
        self.size = 0
        self._head = b""
        self._hash = hashlib.sha256()
        self._decoder: codecs.IncrementalDecoder | None = None
        if media_type == "text/plain":
            self._decoder = codecs.getincrementaldecoder("utf-8")("strict")

    def feed(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > self.max_bytes:
            raise AttachmentRejected("Each file can be at most 5 MiB.", too_large=True)
        if len(self._head) < SNIFF_BYTES:
            self._head += chunk[: SNIFF_BYTES - len(self._head)]
            self._check_signature(final=False)
        if self._decoder is not None:
            self._check_text(chunk, final=False)
        self._hash.update(chunk)

    def finish(self) -> bytes:
        """The file's SHA-256 digest, after the checks that need the whole file."""
        if self.size == 0:
            raise AttachmentRejected("Empty files cannot be attached.")
        self._check_signature(final=True)
        if self._decoder is not None:
            self._check_text(b"", final=True)
        return self._hash.digest()

    def _check_signature(self, *, final: bool) -> None:
        signature = SIGNATURES.get(self.media_type)
        if signature is not None:
            seen = self._head[: len(signature)]
            if not signature.startswith(seen) or (final and seen != signature):
                raise AttachmentRejected(
                    f"The file's content is not {self._label()}; its type or name is wrong."
                )
            return
        # Plain text must not be one of the binary formats in disguise.
        if any(self._head.startswith(other) for other in SIGNATURES.values()):
            raise AttachmentRejected(
                "The file's content is not plain text; its type or name is wrong."
            )

    def _check_text(self, chunk: bytes, *, final: bool) -> None:
        assert self._decoder is not None  # noqa: S101
        try:
            text = self._decoder.decode(chunk, final=final)
        except UnicodeDecodeError:
            raise AttachmentRejected("Text files must be UTF-8 encoded.") from None
        if "\x00" in text:
            raise AttachmentRejected("Text files cannot contain NUL characters.")

    def _label(self) -> str:
        return {"image/png": "a PNG image", "image/jpeg": "a JPEG image",
                "application/pdf": "a PDF document"}[self.media_type]  # fmt: skip


__all__ = [
    "EXTENSIONS",
    "MAX_FILENAME_CHARS",
    "MAX_FILES_PER_REQUEST",
    "MAX_FILES_TOTAL_BYTES",
    "MAX_FILE_BYTES",
    "MAX_REQUEST_BYTES",
    "PROXY_MAX_BODY_BYTES",
    "AttachmentRejected",
    "FileInspector",
    "check_extension",
    "clean_filename",
    "declared_type",
]
