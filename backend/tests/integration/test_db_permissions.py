"""The runtime app role cannot bypass or weaken organisation isolation, or alter the schema."""

import psycopg
import pytest

from tests.integration.conftest import StackUrls, libpq_dsn, new_org

pytestmark = pytest.mark.integration


def app_conn(urls: StackUrls) -> psycopg.Connection:
    return psycopg.connect(libpq_dsn(urls.app_db), autocommit=True)


def test_app_role_has_no_elevated_attributes(urls: StackUrls) -> None:
    with app_conn(urls) as conn:
        row = conn.execute(
            "SELECT current_user, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
            "FROM pg_roles WHERE rolname = current_user"
        ).fetchone()

    assert row == ("resolveai_app", False, False, False, False)


@pytest.mark.parametrize(
    ("statement", "error"),
    [
        ("ALTER TABLE {t} DISABLE ROW LEVEL SECURITY", "must be owner"),
        ("ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY", "must be owner"),
        ("DROP POLICY tenant_isolation ON {t}", "must be owner"),
        ("CREATE POLICY allow_all ON {t} USING (true)", "must be owner"),
        ("CREATE TABLE app_should_not_create (id int)", "permission denied"),
        ("DROP TABLE {t}", "must be owner"),
        ("SET ROLE resolveai_owner", "permission denied"),
    ],
)
def test_app_role_cannot_weaken_isolation_or_change_schema(
    urls: StackUrls, probe_table: str, statement: str, error: str
) -> None:
    with app_conn(urls) as conn, pytest.raises(psycopg.Error, match=error):
        conn.execute(statement.format(t=probe_table))


def test_disabling_row_security_errors_instead_of_returning_all_rows(
    urls: StackUrls, probe_table: str
) -> None:
    with app_conn(urls) as conn:
        conn.execute("SET row_security = off")
        with pytest.raises(psycopg.Error, match="row-level security"):
            conn.execute(f"SELECT * FROM {probe_table}")


def test_owner_role_is_also_subject_to_forced_policies(urls: StackUrls, probe_table: str) -> None:
    with psycopg.connect(libpq_dsn(urls.app_db), autocommit=False) as conn:
        conn.execute("SELECT set_config('app.org_id', %s, true)", (str(new_org()),))
        conn.execute(
            f"INSERT INTO {probe_table} (organization_id, note) "
            "VALUES (current_setting('app.org_id')::uuid, 'for-owner-check')"
        )
        conn.commit()
    with psycopg.connect(libpq_dsn(urls.owner_db), autocommit=True) as conn:
        count = conn.execute(f"SELECT count(*) FROM {probe_table}").fetchone()

    assert count == (0,)


def test_app_role_can_read_but_not_change_migration_history(
    urls: StackUrls, migrated: None
) -> None:
    with app_conn(urls) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchall()
        for statement in (
            "UPDATE alembic_version SET version_num = 'tampered'",
            "DELETE FROM alembic_version",
            "INSERT INTO alembic_version VALUES ('tampered')",
            "TRUNCATE alembic_version",
        ):
            with pytest.raises(psycopg.Error, match="permission denied"):
                conn.execute(statement)
