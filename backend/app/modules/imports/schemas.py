"""Import API schemas (P11; API_DESIGN.md "Imports")."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ImportStatus = Literal[
    "uploaded", "validating", "ready", "importing", "completed", "failed", "cancelled"
]
IssueKind = Literal["error", "duplicate"]


class ImportFieldOut(BaseModel):
    key: str
    label: str
    required: bool
    description: str


class ImportOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    day_first: bool = Field(
        default=True, description="Read 03/04/2025 as 3 April (true) or March 4 (false)."
    )
    analyse: bool = Field(
        default=False,
        description="Queue classification and sentiment analysis for the imported tickets.",
    )


class ImportMappingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mapping: dict[str, str] = Field(
        description="Import field -> CSV column. Unmapped fields are left out.",
        max_length=50,
    )
    options: ImportOptions = ImportOptions()


class ImportCounts(BaseModel):
    total: int
    processed: int
    valid: int
    duplicates: int
    errors: int
    imported: int
    new_customers: int


class ImportJobOut(BaseModel):
    id: uuid.UUID
    original_filename: str
    file_size: int
    status: ImportStatus
    counts: ImportCounts
    failure_reason: str | None
    uploaded_by: uuid.UUID
    created_at: datetime
    updated_at: datetime
    validated_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None


class ImportJobDetailOut(ImportJobOut):
    encoding: str
    delimiter: str
    headers: list[str]
    preview: list[list[str]]
    mapping: dict[str, str]
    suggested_mapping: dict[str, str]
    mapping_problems: list[str]
    options: ImportOptions


class RowIssueDetail(BaseModel):
    field: str
    message: str


class ImportRowIssueOut(BaseModel):
    import_id: uuid.UUID
    row_number: int
    kind: IssueKind
    errors: list[RowIssueDetail]
    values: dict[str, str]
