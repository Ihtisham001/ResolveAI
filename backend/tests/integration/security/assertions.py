"""Reusable security assertions. Each one fails loudly with the evidence that broke it.

They are deliberately small and generic so later modules (tickets, knowledge base, analytics)
use the same definitions of "denied", "hidden" and "leaked" as the identity module.
"""

import json
import uuid
from collections.abc import Iterable
from typing import Any

import httpx2 as httpx

NOT_AUTHENTICATED = 401
FORBIDDEN = 403
NOT_FOUND = 404


def problem(response: httpx.Response) -> dict[str, Any]:
    """The RFC 9457 problem body without the per-request id (so two bodies can be compared)."""
    body = dict(response.json())
    body.pop("request_id", None)
    return body


def assert_unauthenticated(response: httpx.Response) -> None:
    assert response.status_code == NOT_AUTHENTICATED, (response.status_code, response.text)
    assert response.headers.get("www-authenticate", "").startswith("Bearer")


def assert_forbidden(response: httpx.Response) -> None:
    assert response.status_code == FORBIDDEN, (response.status_code, response.text)


def assert_allowed(response: httpx.Response, expected_status: int) -> None:
    """Positive control: the caller was let through and the call succeeded."""
    assert response.status_code == expected_status, (response.status_code, response.text)


def assert_hidden_like_missing(foreign: httpx.Response, missing: httpx.Response) -> None:
    """Another organisation's resource must be indistinguishable from one that does not exist."""
    assert foreign.status_code == NOT_FOUND, (foreign.status_code, foreign.text)
    assert missing.status_code == NOT_FOUND, (missing.status_code, missing.text)
    assert problem(foreign) == problem(missing)


def foreign_ids_in(payload: object, foreign_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """Identifiers from ``foreign_ids`` that appear anywhere in ``payload`` (any nesting)."""
    text = json.dumps(payload, default=str).lower()
    return {value for value in foreign_ids if str(value).lower() in text}


def assert_no_foreign_ids(payload: object, foreign_ids: Iterable[uuid.UUID]) -> None:
    leaked = foreign_ids_in(payload, foreign_ids)
    assert not leaked, f"identifiers of another organisation leaked: {sorted(map(str, leaked))}"
