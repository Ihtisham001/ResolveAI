"""Async database engine, session factory and the per-request session dependency.

Transaction boundaries: one request = one unit of work.

* ``get_db_session`` opens a session. When the endpoint finishes successfully it **commits
  before the response is sent** (``scope="function"``), so a failed commit becomes an error
  response, never a false success.
* Any exception (including HTTP errors raised by the endpoint) rolls the transaction back.
* Every transaction gets the organisation context from ``app.core.tenancy`` (or an empty one).
"""

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, ClassVar

from fastapi import Depends, Request
from sqlalchemy import DateTime, MetaData, pool
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import Settings
from app.core.errors import AppError
from app.core.tenancy import TenantSession

# Deterministic constraint names, so migrations are reviewable and reproducible.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base for all ORM models (app/models.py imports every model module)."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    # Every timestamp is timestamptz (docs/DATABASE_DESIGN.md §1), including bare annotations.
    type_annotation_map: ClassVar[dict[Any, Any]] = {datetime: DateTime(timezone=True)}


def create_migration_engine(url: str) -> AsyncEngine:
    """Engine used by Alembic (owner role). Single-use, so no pool.

    ``hide_parameters=True`` as for the application engine: a failing data migration must not
    print row values (customer emails, ticket text) into the migration output or CI logs.
    """
    return create_async_engine(url, poolclass=pool.NullPool, hide_parameters=True)


class DatabaseUnavailableError(AppError):
    status_code = 503
    error_type = "service-unavailable"
    title = "Service unavailable"


class Database:
    """Owns the connection pool. One instance per process, created at application startup."""

    def __init__(
        self,
        url: str,
        *,
        pool_size: int = 5,
        max_overflow: int = 5,
        pool_timeout: float = 10.0,
        pool_recycle: int = 1800,
    ) -> None:
        self.engine: AsyncEngine = create_async_engine(
            url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_timeout=pool_timeout,
            pool_recycle=pool_recycle,
            pool_pre_ping=True,
            # Default, stated explicitly: connections are rolled back when returned to the pool,
            # which also discards any transaction-local organisation setting.
            pool_reset_on_return="rollback",
            # Never render bound parameter values (customer emails, ticket text, token hashes)
            # into exception messages or SQL logs. The SQL statement itself is still shown.
            hide_parameters=True,
        )
        self.sessionmaker: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self.engine,
            sync_session_class=TenantSession,
            expire_on_commit=False,
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> "Database | None":
        if settings.database_url is None:
            return None
        return cls(
            settings.database_url.get_secret_value(),
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout_seconds,
            pool_recycle=settings.db_pool_recycle_seconds,
        )

    async def dispose(self) -> None:
        await self.engine.dispose()


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    database: Database | None = getattr(request.app.state, "db", None)
    if database is None:
        raise DatabaseUnavailableError("The database is not configured.")
    async with database.sessionmaker() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


# scope="function": the commit above runs before the response is sent (see module docstring).
DbSession = Annotated[AsyncSession, Depends(get_db_session, scope="function")]
