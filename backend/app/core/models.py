"""Shared ORM column helpers.

The migrations (``migrations/versions``) are the source of truth for the schema, including what
the ORM cannot express: Row-Level Security, grants, triggers and functions. The models mirror the
tables for querying; ``test_orm_models_match_the_migrated_schema`` (tests/integration/
test_identity_schema.py) fails if the two diverge.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, FetchedValue, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ids import uuid7


def uuid_pk() -> Mapped[uuid.UUID]:
    """UUIDv7 primary key, generated in Python (docs/DATABASE_DESIGN.md §1)."""
    return mapped_column(primary_key=True, default=uuid7)


def created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


def updated_at() -> Mapped[datetime]:
    """Maintained by the ``set_updated_at`` trigger on every UPDATE."""
    return mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )
