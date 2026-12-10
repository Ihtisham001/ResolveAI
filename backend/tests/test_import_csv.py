"""CSV reading, field mapping and row cleaning for imports (P11-T1, P11-T2). Pure, no database."""

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.modules.imports import csvfile
from app.modules.imports.csvfile import ImportFileError, iter_rows, sniff
from app.modules.imports.fields import mapping_problems, suggest_mapping
from app.modules.imports.rows import CleanRow, Issue, RowContext, clean_row

HEADER = "Ticket ID,Subject,Description,Email,Status,Priority,Category,Created,Resolved,Closed\n"
ROW = "T-1,Card declined,My card was declined twice.,ann@example.com,resolved,urgent,Billing,2025-03-14 09:30,2025-03-14 12:00,\n"  # noqa: E501
BILLING = uuid.UUID(int=1)
AGENT = uuid.UUID(int=2)


# --- reading the file ---------------------------------------------------------------------


def test_utf8_with_bom_comma_header_preview_and_count() -> None:
    sniffed = sniff(("﻿" + HEADER + ROW * 3).encode())
    assert sniffed.encoding == "utf-8"
    assert sniffed.delimiter == ","
    assert sniffed.headers[0] == "Ticket ID"  # no BOM left on the first name
    assert sniffed.total_rows == 3
    assert sniffed.preview[0][1] == "Card declined"


@pytest.mark.parametrize(
    ("content", "encoding"),
    [
        ("Subject;Beschreibung\nÄrger;Größe\n".encode("cp1252"), "windows-1252"),
        ("Subject\tBody\nCafé\tcrème\n".encode("utf-16"), "utf-16"),
        ("Subject|Body\nnaïve|ok\n".encode(), "utf-8"),
    ],
)
def test_encodings_and_delimiters(content: bytes, encoding: str) -> None:
    sniffed = sniff(content)
    assert sniffed.encoding == encoding
    text = csvfile.read_text(content, encoding)
    rows = list(iter_rows(text, sniffed.delimiter))
    assert len(rows) == 1 and len(rows[0][1]) == 2


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "empty"),
        (b"PK\x03\x04rest-of-a-zip", "Excel workbook"),
        (b"%PDF-1.7", "PDF"),
        (b"Subject,Body\nhi\x00there,x\n", "NUL"),
        (b"Subject,Body\n\x81\x8d\x8f,x\n", "not UTF-8"),  # undefined in Windows-1252 too
        (b"Subject,subject\nx,y\n", "more than once"),
        (b"Subject,,Body\nx,y,z\n", "no name"),
        (b"Subject,Body\n", "no data rows"),
        (b'Subject,Body\n"unterminated,x\n', "malformed"),
    ],
)
def test_files_refused_with_a_reason(content: bytes, message: str) -> None:
    with pytest.raises(ImportFileError, match=message):
        sniff(content)


def test_row_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(csvfile, "MAX_DATA_ROWS", 3)
    sniff(b"Subject\na\nb\nc\n")
    with pytest.raises(ImportFileError, match="more than 3 rows"):
        sniff(b"Subject\na\nb\nc\nd\n")


def test_blank_lines_skipped_and_row_numbers_are_spreadsheet_rows() -> None:
    text = 'Subject,Body\n\na,"two\nlines"\n,\nb,c\n'
    assert [number for number, _ in iter_rows(text, ",")] == [4, 6]


# --- mapping --------------------------------------------------------------------------------


def test_suggested_mapping_uses_synonyms_once() -> None:
    headers = [
        "Ticket ID", "Subject", "Description", "Email", "Status", "Priority", "Category",
        "Created", "Resolved", "Closed", "Agent",
    ]  # fmt: skip
    mapping = suggest_mapping(headers)
    assert mapping == {
        "external_id": "Ticket ID", "subject": "Subject", "description": "Description",
        "customer_email": "Email", "status": "Status", "priority": "Priority",
        "category": "Category", "created_at": "Created", "resolved_at": "Resolved",
        "closed_at": "Closed", "assignee_email": "Agent",
    }  # fmt: skip
    assert mapping_problems(mapping, headers) == []


def test_mapping_problems() -> None:
    headers = ["Subject", "Body"]
    problems = mapping_problems({"subject": "Subject", "description": "Subject", "x": "Body",
                                 "created_at": "Missing"}, headers)  # fmt: skip
    assert any("mapped to both" in p for p in problems)
    assert any('"x" is not an import field' in p for p in problems)
    assert any('"Missing" is not in the file' in p for p in problems)
    assert any("customer_email or customer_external_id" in p for p in problems)


# --- rows -------------------------------------------------------------------------------------

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
HEADERS = HEADER.strip().split(",")
MAPPING = suggest_mapping(HEADERS)


def context(*, day_first: bool = True, timezone: str = "Asia/Kolkata") -> RowContext:
    return RowContext(
        timezone=ZoneInfo(timezone),
        now=NOW,
        day_first=day_first,
        categories={"billing": BILLING, "payment_issues": BILLING},
        staff={"agent@example.com": AGENT},
    )


def row(**changes: str) -> list[str]:
    values = dict(zip(HEADERS, ROW.strip("\n").split(","), strict=True))
    values.update(changes)
    return [values[h] for h in HEADERS]


def clean(values: list[str], ctx: RowContext | None = None) -> CleanRow | list[Issue]:
    return clean_row(2, values, HEADERS, MAPPING, ctx or context())


def issues(values: list[str], ctx: RowContext | None = None) -> dict[str, str]:
    result = clean(values, ctx)
    assert isinstance(result, list), result
    return {issue.field: issue.message for issue in result}


def test_a_valid_row_is_cleaned() -> None:
    result = clean(row(Subject="  Card   declined ", Email="Ann@Example.com"))
    assert isinstance(result, CleanRow)
    assert result.subject == "Card declined"
    assert result.customer_email == "ann@example.com"
    assert (result.status, result.priority, result.category_id) == ("resolved", "critical", BILLING)
    # No offset: the organisation's timezone (IST, UTC+5:30).
    assert result.created_at == datetime(2025, 3, 14, 4, 0, tzinfo=UTC)
    assert result.resolved_at == datetime(2025, 3, 14, 6, 30, tzinfo=UTC)
    assert result.external_ref == "T-1"


def test_dates_iso_offsets_and_slashes() -> None:
    zulu = clean(row(Created="2025-03-04T10:00:00Z", Resolved="2025-03-05"))
    assert isinstance(zulu, CleanRow) and zulu.created_at == datetime(2025, 3, 4, 10, tzinfo=UTC)
    day_first = clean(row(Created="03/04/2025 10:00", Resolved="05/04/2025"))
    assert isinstance(day_first, CleanRow) and day_first.created_at.month == 4
    month_first = clean(row(Created="03/04/2025 10:00", Resolved="05/04/2025"),
                        context(day_first=False))  # fmt: skip
    assert isinstance(month_first, CleanRow) and month_first.created_at.month == 3


def test_status_defaults_from_the_times() -> None:
    mapping = {k: v for k, v in MAPPING.items() if k != "status"}
    closed = clean_row(2, row(Closed="2025-03-15 08:00"), HEADERS, mapping, context())
    assert isinstance(closed, CleanRow) and closed.status == "closed"
    assert closed.resolved_at == datetime(2025, 3, 14, 6, 30, tzinfo=UTC)
    open_ = clean_row(2, row(Resolved=""), HEADERS, mapping, context())
    assert isinstance(open_, CleanRow) and open_.status == "open" and open_.resolved_at is None


@pytest.mark.parametrize(
    ("changes", "field", "message"),
    [
        ({"Subject": ""}, "subject", "is required"),
        ({"Subject": "x" * 201}, "subject", "longer than 200"),
        ({"Description": "x" * 10_001}, "description", "longer than 10,000"),
        ({"Email": "not-an-email"}, "customer_email", "not a valid email"),
        ({"Email": ""}, "customer_email", "customer email or customer ID is required"),
        ({"Status": "frozen"}, "status", "not a known status"),
        ({"Priority": "p9"}, "priority", "not a known priority"),
        ({"Category": "Shipping"}, "category", "not one of your categories"),
        ({"Created": "yesterday"}, "created_at", "not a date"),
        ({"Created": "1999-12-31"}, "created_at", "before 2000 or in the future"),
        ({"Created": "2027-01-01"}, "created_at", "before 2000 or in the future"),
        ({"Resolved": "2025-03-13"}, "resolved_at", "before created_at"),
        ({"Resolved": ""}, "resolved_at", "required when the status is resolved"),
        ({"Status": "open"}, "status", "resolved or closed time is given"),
        ({"Status": "closed", "Closed": ""}, "closed_at", "required when the status is closed"),
        ({"Status": "closed", "Closed": "2025-03-14 11:00"}, "closed_at", "before resolved_at"),
        ({"Closed": "2025-03-15"}, "closed_at", "status is resolved, not closed"),
    ],
)
def test_row_rules(changes: dict[str, str], field: str, message: str) -> None:
    found = issues(row(**changes))
    assert field in found and message in found[field], found


def test_every_problem_of_a_row_is_reported_at_once() -> None:
    found = issues(row(Subject="", Email="nope", Priority="p9"))
    assert set(found) == {"subject", "customer_email", "priority"}


def test_extra_values_beyond_the_header() -> None:
    assert issues([*row(), "surplus"]) == {"row": "has 11 values but the header has 10"}
    assert isinstance(clean([*row(), ""]), CleanRow)  # a trailing delimiter is fine


def test_content_hash_ignores_case_and_spacing_but_not_time() -> None:
    a = clean(row())
    b = clean(row(Subject="CARD  declined", Description="my card was  declined twice."))
    c = clean(row(Created="2025-03-14 09:31"))
    assert isinstance(a, CleanRow) and isinstance(b, CleanRow) and isinstance(c, CleanRow)
    assert a.content_hash == b.content_hash != c.content_hash
