"""Alembic migrations: single head, full up/down cycle, owner-only execution."""

import psycopg
import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from tests.integration.conftest import StackUrls, alembic_config, libpq_dsn, reset_migrations

pytestmark = pytest.mark.integration


def current_version(urls: StackUrls) -> list[str]:
    with psycopg.connect(libpq_dsn(urls.owner_db)) as conn:
        return [row[0] for row in conn.execute("SELECT version_num FROM alembic_version")]


def test_single_head_and_every_revision_has_downgrade(urls: StackUrls) -> None:
    script = ScriptDirectory.from_config(alembic_config(urls.owner_db))

    assert len(script.get_heads()) == 1
    for revision in script.walk_revisions():
        assert callable(getattr(revision.module, "downgrade", None))


def app_privileges_on_version_table(urls: StackUrls) -> dict[str, bool]:
    with psycopg.connect(libpq_dsn(urls.owner_db)) as conn:
        row = conn.execute(
            "SELECT has_table_privilege('resolveai_app', 'alembic_version', 'SELECT'),"
            " has_table_privilege('resolveai_app', 'alembic_version', 'INSERT'),"
            " has_table_privilege('resolveai_app', 'alembic_version', 'UPDATE'),"
            " has_table_privilege('resolveai_app', 'alembic_version', 'DELETE'),"
            " has_table_privilege('resolveai_app', 'alembic_version', 'TRUNCATE')"
        ).fetchone()
    assert row is not None
    return dict(zip(("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"), row, strict=True))


def test_fresh_database_migration_revokes_app_writes_on_version_table(urls: StackUrls) -> None:
    """Runs against a brand-new alembic_version on EVERY run (not only the first ever run)."""
    config = alembic_config(urls.owner_db)
    try:
        reset_migrations(urls)
        with psycopg.connect(libpq_dsn(urls.owner_db)) as conn:
            exists = conn.execute("SELECT to_regclass('public.alembic_version')").fetchone()
        assert exists == (None,), "precondition: version table must not exist before upgrading"

        command.upgrade(config, "head")

        assert app_privileges_on_version_table(urls) == {
            "SELECT": True,
            "INSERT": False,
            "UPDATE": False,
            "DELETE": False,
            "TRUNCATE": False,
        }
    finally:
        command.upgrade(config, "head")


def test_upgrade_downgrade_upgrade_cycle(urls: StackUrls) -> None:
    config = alembic_config(urls.owner_db)
    head = ScriptDirectory.from_config(config).get_current_head()
    try:
        reset_migrations(urls)  # start from a never-migrated database
        command.upgrade(config, "head")
        assert current_version(urls) == [head]
        command.downgrade(config, "base")
        assert current_version(urls) == []
        command.upgrade(config, "head")
        assert current_version(urls) == [head]
    finally:
        command.upgrade(config, "head")


def test_migration_objects_are_owned_by_owner_role(urls: StackUrls, migrated: None) -> None:
    with psycopg.connect(libpq_dsn(urls.owner_db)) as conn:
        owner = conn.execute(
            "SELECT tableowner FROM pg_tables WHERE tablename = 'alembic_version'"
        ).fetchone()

    assert owner == ("resolveai_owner",)


def test_app_role_cannot_run_migrations(urls: StackUrls, migrated: None) -> None:
    # SQLSTATE 42501 (insufficient_privilege): "permission denied" or "must be owner of ...",
    # depending on which object the first migration step touches.
    with pytest.raises(DBAPIError) as raised:
        command.downgrade(alembic_config(urls.app_db), "base")
    assert isinstance(raised.value.orig, psycopg.errors.InsufficientPrivilege)

    assert current_version(urls) == [
        ScriptDirectory.from_config(alembic_config(urls.owner_db)).get_current_head()
    ]


def test_migrations_require_owner_url(monkeypatch: pytest.MonkeyPatch, urls: StackUrls) -> None:
    monkeypatch.delenv("RESOLVEAI_MIGRATION_DATABASE_URL", raising=False)
    config = alembic_config(urls.owner_db)
    config.attributes.pop("database_url")
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="RESOLVEAI_MIGRATION_DATABASE_URL is not set"):
            command.upgrade(config, "head")
    finally:
        get_settings.cache_clear()


def test_offline_sql_generation(urls: StackUrls, capsys: pytest.CaptureFixture[str]) -> None:
    command.upgrade(alembic_config(urls.owner_db), "head", sql=True)

    sql = capsys.readouterr().out
    assert "CREATE TABLE alembic_version" in sql
    assert "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLE alembic_version" in sql
