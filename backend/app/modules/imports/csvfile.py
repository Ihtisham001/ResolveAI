"""Reading an uploaded CSV (P11-T1; FR-10.1, FR-10.4; SECURITY_DESIGN.md §1 "Imports").

Pure functions, no I/O. The standard library's ``csv`` module streams rows (D-P11T2-1: no Pandas,
which the roadmap suggested, because rows are validated one at a time and the extra dependency
buys nothing here).

* **Encoding** (D-P11T1-2): a UTF-8 or UTF-16 byte order mark decides; otherwise strict UTF-8,
  then strict Windows-1252 (what spreadsheet programs on Windows save). Anything else, NUL
  characters and known binary formats (Excel, ZIP, PDF) are refused with a clear message.
* **Delimiter**: comma, semicolon, tab or pipe, sniffed from the start of the file.
* **Header row**: required, at most ``MAX_COLUMNS`` unique non-empty names of at most
  ``MAX_HEADER_CHARS`` characters (compared case-insensitively).
* At most ``MAX_DATA_ROWS`` data rows. Row numbers are spreadsheet rows: the header is row 1.
"""

import csv
import io
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

MAX_FILE_BYTES: Final = 9 * 1024 * 1024 + 512 * 1024  # under the 10 MiB Next.js proxy limit
MAX_DATA_ROWS: Final = 100_000
MAX_COLUMNS: Final = 50
MAX_HEADER_CHARS: Final = 100
MAX_FIELD_CHARS: Final = 20_000
PREVIEW_ROWS: Final = 5
PREVIEW_VALUE_CHARS: Final = 200
SNIFF_CHARS: Final = 64 * 1024
DELIMITERS: Final = ",;\t|"

_BINARY_SIGNATURES: Final = (
    (b"PK\x03\x04", "an Excel workbook or ZIP archive; save it as CSV first"),
    (b"\xd0\xcf\x11\xe0", "an old Excel workbook; save it as CSV first"),
    (b"%PDF", "a PDF document"),
)


class ImportFileError(Exception):
    """The file as a whole cannot be read; the message is safe to show to the uploader."""


@dataclass(frozen=True)
class SniffedFile:
    encoding: str
    delimiter: str
    headers: list[str]
    preview: list[list[str]]
    total_rows: int


def decode(content: bytes) -> tuple[str, str]:
    """``(text, encoding name)``; ``ImportFileError`` for files that are not text we accept."""
    if not content:
        raise ImportFileError("The file is empty.")
    for signature, what in _BINARY_SIGNATURES:
        if content.startswith(signature):
            raise ImportFileError(f"This is {what}, not a CSV file.")
    if content.startswith(b"\xef\xbb\xbf"):
        candidates = [("utf-8-sig", "utf-8")]
    elif content.startswith((b"\xff\xfe", b"\xfe\xff")):
        candidates = [("utf-16", "utf-16")]
    else:
        candidates = [("utf-8", "utf-8"), ("cp1252", "windows-1252")]
    for codec, name in candidates:
        try:
            text = content.decode(codec)
        except UnicodeDecodeError:
            continue
        if "\x00" in text:
            raise ImportFileError("The file contains NUL characters; it is not a text CSV file.")
        return text, name
    raise ImportFileError("The file is not UTF-8, UTF-16 or Windows-1252 text.")


def sniff_delimiter(text: str) -> str:
    sample = text[:SNIFF_CHARS]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=DELIMITERS).delimiter
    except csv.Error:
        first_line = sample.split("\n", 1)[0]
        counts = {d: first_line.count(d) for d in DELIMITERS}
        delimiter = max(counts, key=lambda d: counts[d]) if any(counts.values()) else ","
    return delimiter


def clean_text(value: str) -> str:
    """Unicode NFC and surrounding whitespace removed (FR-10.4)."""
    return unicodedata.normalize("NFC", value).strip()


def _reader(text: str, delimiter: str) -> Iterator[list[str]]:
    return csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)


def _headers(row: list[str] | None) -> list[str]:
    if row is None:
        raise ImportFileError("The file has no header row.")
    headers = [clean_text(name) for name in row]
    while headers and headers[-1] == "":  # trailing delimiters
        headers.pop()
    if not headers:
        raise ImportFileError("The header row is empty.")
    if len(headers) > MAX_COLUMNS:
        raise ImportFileError(f"The file has {len(headers)} columns; at most {MAX_COLUMNS}.")
    seen: set[str] = set()
    for position, name in enumerate(headers, start=1):
        if not name:
            raise ImportFileError(f"Column {position} has no name in the header row.")
        if len(name) > MAX_HEADER_CHARS:
            raise ImportFileError(
                f"Column {position}'s name is longer than {MAX_HEADER_CHARS} characters."
            )
        if name.casefold() in seen:
            raise ImportFileError(f'The column name "{name}" appears more than once.')
        seen.add(name.casefold())
    return headers


def iter_rows(text: str, delimiter: str) -> Iterator[tuple[int, list[str]]]:
    """``(spreadsheet row number, values)`` for every non-blank data row after the header.

    ``ImportFileError`` when the CSV structure itself is broken (bad quoting, a giant field,
    too many rows): no row after that point could be trusted.
    """
    reader = _reader(text, delimiter)
    data_rows = 0
    row_number = 1
    try:
        next(reader, None)  # the header, checked by sniff()
        for row in reader:
            row_number = reader.line_num  # type: ignore[attr-defined]
            if not any(value.strip() for value in row):
                continue
            data_rows += 1
            if data_rows > MAX_DATA_ROWS:
                raise ImportFileError(
                    f"The file has more than {MAX_DATA_ROWS:,} rows; split it into smaller files."
                )
            if any(len(value) > MAX_FIELD_CHARS for value in row):
                raise ImportFileError(
                    f"Line {row_number}: a value is longer than {MAX_FIELD_CHARS:,} characters."
                )
            yield row_number, row
    except csv.Error as error:
        raise ImportFileError(
            f"Line {reader.line_num}: the CSV is malformed ({error})."  # type: ignore[attr-defined]
        ) from None


def sniff(content: bytes) -> SniffedFile:
    """Check the whole file once at upload: encoding, delimiter, header, row count, preview."""
    text, encoding = decode(content)
    delimiter = sniff_delimiter(text)
    reader = _reader(text, delimiter)
    try:
        headers = _headers(next(reader, None))
    except csv.Error as error:
        raise ImportFileError(f"The header row is malformed ({error}).") from None
    preview: list[list[str]] = []
    total = 0
    for _, row in iter_rows(text, delimiter):
        total += 1
        if len(preview) < PREVIEW_ROWS:
            preview.append([clean_text(value)[:PREVIEW_VALUE_CHARS] for value in row])
    if total == 0:
        raise ImportFileError("The file has a header row but no data rows.")
    return SniffedFile(encoding, delimiter, headers, preview, total)


def read_text(content: bytes, encoding: str) -> str:
    """The text of a file ``sniff()`` accepted, decoded the same way."""
    codec = {"utf-8": "utf-8-sig", "utf-16": "utf-16", "windows-1252": "cp1252"}[encoding]
    return content.decode(codec)
