"""Cursor pagination for list endpoints (API_DESIGN.md §1: ``?limit=25&cursor=…`` →
``{items, next_cursor}``).

Lists are ordered newest first by their UUIDv7 primary key, which is time-ordered. The cursor is
the id of the last item on the previous page; clients must treat it as opaque. Keyset pagination
stays fast and stable while rows are added (no skipped or repeated items, unlike offsets).
"""

import uuid
from typing import Annotated

from fastapi import Query
from pydantic import BaseModel

from app.core.errors import AppError

DEFAULT_LIMIT = 25
MAX_LIMIT = 100


class InvalidCursorError(AppError):
    status_code = 400
    error_type = "bad-request"
    title = "Bad request"

    def __init__(self) -> None:
        super().__init__("The cursor is not valid. Start again without a cursor.")


class PageParams(BaseModel):
    limit: int
    after: uuid.UUID | None


def page_params(
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=64)] = None,
) -> PageParams:
    if cursor is None:
        return PageParams(limit=limit, after=None)
    try:
        return PageParams(limit=limit, after=uuid.UUID(cursor))
    except ValueError:
        raise InvalidCursorError() from None


class Page[ItemT](BaseModel):
    items: list[ItemT]
    next_cursor: str | None


__all__ = ["DEFAULT_LIMIT", "MAX_LIMIT", "Page", "PageParams", "page_params"]
