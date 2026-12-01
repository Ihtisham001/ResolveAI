"""Alembic environment: async migrations run as the database OWNER role.

The URL comes from (in order):
1. ``config.attributes["database_url"]`` (set programmatically, e.g. by tests), or
2. ``RESOLVEAI_MIGRATION_DATABASE_URL`` (resolveai_owner).

The runtime app role is deliberately not used: it cannot create or alter tables.
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.core.database import Base

# Models are imported here as they are added (P2-T1 onwards), so autogenerate can see them.

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    url = config.attributes.get("database_url")
    if url:
        return str(url)
    secret = get_settings().migration_database_url
    if secret is None:
        raise RuntimeError(
            "RESOLVEAI_MIGRATION_DATABASE_URL is not set. Migrations must run as the database "
            "owner role (resolveai_owner); see infra/README.md."
        )
    return secret.get_secret_value()


def run_migrations_offline() -> None:
    """Emit SQL to stdout without connecting (``alembic upgrade head --sql``)."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_sync(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(_database_url(), poolclass=pool.NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run_sync)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
