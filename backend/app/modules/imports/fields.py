"""Import target fields, mapping suggestions and mapping checks (P11-T1; FR-10.2).

A mapping is ``{target field: CSV column name}``. Required: subject, description, created_at and
a customer (email or external id). Every other field is optional; an unmapped field gets the
default described in ``rows.py``.
"""

import re
from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    required: bool
    description: str
    synonyms: tuple[str, ...]


FIELDS: Final = (
    FieldSpec(
        "external_id",
        "Ticket ID",
        False,
        "The ticket's id in the old system. Rows whose id was already imported are skipped.",
        (
            "external_id",
            "ticket_id",
            "ticket_number",
            "ticket_no",
            "id",
            "case_id",
            "case_number",
            "number",
            "ref",
            "reference",
        ),
    ),
    FieldSpec(
        "subject",
        "Subject",
        True,
        "Up to 200 characters.",
        ("subject", "title", "summary", "ticket_subject", "issue"),
    ),
    FieldSpec(
        "description",
        "Description",
        True,
        "The customer's first message, up to 10,000 characters.",
        (
            "description",
            "body",
            "message",
            "details",
            "content",
            "text",
            "ticket_description",
            "comment",
            "first_message",
        ),
    ),
    FieldSpec(
        "customer_email",
        "Customer email",
        False,
        "Matches an existing customer, or creates one. Needed unless a customer ID is mapped.",
        (
            "customer_email",
            "email",
            "requester_email",
            "contact_email",
            "customer_e_mail",
            "e_mail",
            "from",
            "from_email",
        ),
    ),
    FieldSpec(
        "customer_name",
        "Customer name",
        False,
        "Used only for new customers.",
        (
            "customer_name",
            "name",
            "requester_name",
            "contact_name",
            "requester",
            "full_name",
            "customer",
        ),
    ),
    FieldSpec(
        "customer_external_id",
        "Customer ID",
        False,
        "The customer's id in the old system; matched before the email.",
        (
            "customer_id",
            "customer_external_id",
            "requester_id",
            "contact_id",
            "client_id",
            "account_id",
        ),
    ),
    FieldSpec(
        "status",
        "Status",
        False,
        "open, in progress, pending, resolved, closed or escalated (common synonyms accepted). "
        "Unmapped or empty: closed if a closed time is given, resolved if a resolved time is, "
        "else open.",
        ("status", "state", "ticket_status"),
    ),
    FieldSpec(
        "priority",
        "Priority",
        False,
        "low, medium, high or critical (urgent, normal, P1 to P4 accepted). Default medium.",
        ("priority", "urgency", "severity", "ticket_priority"),
    ),
    FieldSpec(
        "category",
        "Category",
        False,
        "The name or key of one of your categories; create missing ones in Settings first.",
        ("category", "type", "topic", "issue_type", "ticket_type", "queue", "group"),
    ),
    FieldSpec(
        "assignee_email",
        "Assignee email",
        False,
        "The email of an agent or admin of your organisation.",
        (
            "assignee_email",
            "assignee",
            "agent_email",
            "agent",
            "owner",
            "owner_email",
            "assigned_to",
        ),
    ),
    FieldSpec(
        "created_at",
        "Created at",
        True,
        "Date and time, e.g. 2025-03-14 09:30 or 2025-03-14T09:30:00Z. Without an offset the "
        "organisation's timezone applies.",
        (
            "created_at",
            "created",
            "date",
            "created_date",
            "date_created",
            "opened_at",
            "opened",
            "submitted_at",
            "creation_date",
            "created_on",
            "timestamp",
        ),
    ),
    FieldSpec(
        "first_response_at",
        "First response at",
        False,
        "When an agent first replied.",
        (
            "first_response_at",
            "first_response",
            "first_reply_at",
            "first_replied_at",
            "first_response_time",
            "responded_at",
        ),
    ),
    FieldSpec(
        "resolved_at",
        "Resolved at",
        False,
        "Needed when the status is resolved.",
        (
            "resolved_at",
            "resolved",
            "solved_at",
            "solved",
            "resolution_date",
            "resolved_date",
            "resolved_on",
        ),
    ),
    FieldSpec(
        "closed_at",
        "Closed at",
        False,
        "Needed when the status is closed.",
        ("closed_at", "closed", "closed_date", "closed_on", "closure_date"),
    ),
)
FIELD_KEYS: Final = frozenset(spec.key for spec in FIELDS)
REQUIRED: Final = tuple(spec.key for spec in FIELDS if spec.required)
CUSTOMER_KEYS: Final = ("customer_email", "customer_external_id")


def normalise_header(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")


def suggest_mapping(headers: list[str]) -> dict[str, str]:
    """Each field gets the first header matching its earliest synonym; a header is used once."""
    normalised = {normalise_header(header): header for header in reversed(headers)}
    used: set[str] = set()
    mapping: dict[str, str] = {}
    for spec in FIELDS:
        for synonym in spec.synonyms:
            header = normalised.get(synonym)
            if header is not None and header not in used:
                mapping[spec.key] = header
                used.add(header)
                break
    return mapping


def mapping_problems(mapping: dict[str, str], headers: list[str]) -> list[str]:
    """Why a mapping cannot be used (empty: it can)."""
    problems: list[str] = []
    known = set(headers)
    used: dict[str, str] = {}
    for key, header in mapping.items():
        if key not in FIELD_KEYS:
            problems.append(f'"{key}" is not an import field.')
        elif header not in known:
            problems.append(f'The column "{header}" is not in the file.')
        elif header in used:
            problems.append(f'The column "{header}" is mapped to both {used[header]} and {key}.')
        else:
            used[header] = key
    for key in REQUIRED:
        if key not in mapping:
            problems.append(f"{key} must be mapped.")
    if not any(key in mapping for key in CUSTOMER_KEYS):
        problems.append("customer_email or customer_external_id must be mapped.")
    return problems
