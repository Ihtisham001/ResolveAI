"""PostgreSQL Row-Level Security for every declared table, as the real app role (no mocks).

Every negative probe has a positive control in the same shape: the same statement in the row's
own organisation succeeds, so a rejection is caused by isolation and not by a broken statement.
All probes run in transactions that are rolled back, so they leave no data behind.
"""

import secrets
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import psycopg
import pytest

from app.core.ids import uuid7
from tests.integration.conftest import StackUrls, libpq_dsn
from tests.integration.identity import (
    FAKE_ARGON2ID,
    as_owner,
    create_org,
    row_ids,
    scalar,
    system_role,
    token_hash,
)
from tests.integration.security.registry import TABLES, TABLES_BY_NAME, Table, TableKind

APP_ROLE = "resolveai_app"
INSUFFICIENT_PRIVILEGE = "42501"  # both "permission denied" and "violates row-level security"
INVALID_TEXT = "22P02"  # invalid input syntax for type uuid

# Tables without an organisation, and why they are not tenant data.
GLOBAL_TABLES = {
    "permissions": "global permission catalogue, read-only for the app",
    "role_permissions": "grants of roles; visibility follows roles (RLS), read-only for the app",
    "alembic_version": "migration bookkeeping, read-only for the app",
}

IDS = [table.name for table in TABLES]


@dataclass(frozen=True)
class Tenant:
    id: uuid.UUID
    rows: dict[str, uuid.UUID]  # table -> id of one row of this organisation
    admin_id: uuid.UUID


def make_tenant(urls: StackUrls, label: str) -> Tenant:
    org = create_org(urls, label)  # one row in every tenant table, written as the app role
    role_id = uuid7()
    with as_owner(urls, org.id) as conn:  # custom roles are maintained by migrations (owner)
        conn.execute(
            "INSERT INTO roles (id, organization_id, key, name) VALUES (%s, %s, %s, 'Custom')",
            (role_id, org.id, f"custom_{secrets.token_hex(3)}"),
        )
    return Tenant(org.id, {**row_ids(org), "roles": role_id}, org.admin_id)


@pytest.fixture(scope="module")
def tenants(urls: StackUrls, migrated: None) -> tuple[Tenant, Tenant]:
    return make_tenant(urls, "rls-a"), make_tenant(urls, "rls-b")


@contextmanager
def app_txn(urls: StackUrls, setting: str) -> Iterator[psycopg.Connection]:
    """One app-role transaction with ``app.org_id`` set exactly as the app does; rolled back."""
    with psycopg.connect(libpq_dsn(urls.app_db)) as conn:
        try:
            conn.execute("SELECT set_config('app.org_id', %s, true)", (setting,))
            yield conn
        finally:
            conn.rollback()


def outcome(urls: StackUrls, setting: str, sql: str, params: tuple[object, ...]) -> int | str:
    """Rows affected/counted, or the SQLSTATE of the error."""
    with app_txn(urls, setting) as conn:
        try:
            cursor = conn.execute(sql, params)
        except psycopg.Error as error:
            return str(error.sqlstate)
        if sql.lstrip().upper().startswith("SELECT"):
            row = cursor.fetchone()
            return int(row[0]) if row else 0
        return cursor.rowcount


def count_sql(table: Table) -> str:
    return f"SELECT count(*) FROM {table.name} WHERE id = %s"


def insert_for(
    table: Table, org: uuid.UUID, admin: uuid.UUID, conn: psycopg.Connection
) -> tuple[str, tuple[object, ...]]:
    """A valid INSERT of a new row belonging to ``org``."""
    new = uuid7()
    email = f"probe-{secrets.token_hex(4)}@example.test"
    match table.name:
        case "organizations":
            return (
                "INSERT INTO organizations (id, name, slug) VALUES (%s, 'Probe', %s)",
                (org, f"probe-{secrets.token_hex(5)}"),
            )
        case "users":
            return (
                "INSERT INTO users (id, organization_id, email, password_hash, full_name, "
                "role_id) VALUES (%s, %s, %s, %s, 'Probe', %s)",
                (new, org, email, FAKE_ARGON2ID, system_role(conn, "agent")),
            )
        case "customers":
            return (
                "INSERT INTO customers (id, organization_id, email) VALUES (%s, %s, %s)",
                (new, org, email),
            )
        case "auth_sessions":
            return (
                "INSERT INTO auth_sessions (id, organization_id, user_id, refresh_token_hash, "
                "family_id, expires_at) VALUES (%s, %s, %s, %s, %s, now() + interval '1 day')",
                (new, org, admin, token_hash(), uuid7()),
            )
        case "invitations":
            return (
                "INSERT INTO invitations (id, organization_id, email, role_id, token_hash, "
                "invited_by, expires_at) VALUES (%s, %s, %s, %s, %s, %s, "
                "now() + interval '1 day')",
                (new, org, email, system_role(conn, "agent"), token_hash(), admin),
            )
        case "roles":
            return (
                "INSERT INTO roles (id, organization_id, key, name) VALUES (%s, %s, %s, 'P')",
                (new, org, f"probe_{secrets.token_hex(3)}"),
            )
        case "audit_logs":
            return (
                "INSERT INTO audit_logs (id, organization_id, action) VALUES (%s, %s, 'probe')",
                (new, org),
            )
    raise AssertionError(f"no INSERT probe for {table.name}: add one when declaring the table")


# ------------------------------------------------------------------ registry completeness


def test_every_table_is_declared_as_tenant_or_global(urls: StackUrls, migrated: None) -> None:
    with as_owner(urls) as conn:
        rows = conn.execute(
            "SELECT c.relname, EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid "
            "AND a.attname = 'organization_id' AND NOT a.attisdropped) "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') "
            "AND left(c.relname, 1) <> '_'"  # test-only probe tables
        ).fetchall()
    tables = {name: has_org for name, has_org in rows}
    undeclared = sorted(set(tables) - set(TABLES_BY_NAME) - set(GLOBAL_TABLES))
    assert not undeclared, (
        f"tables missing from tests/integration/security/registry.py: {undeclared}. "
        "Declare tenant tables in TABLES (or global ones in GLOBAL_TABLES with a reason)."
    )
    stale = sorted((set(TABLES_BY_NAME) | set(GLOBAL_TABLES)) - set(tables))
    assert not stale, f"declared tables that do not exist: {stale}"
    misfiled = sorted(name for name in GLOBAL_TABLES if tables[name])
    assert not misfiled, f"tables with an organization_id cannot be global: {misfiled}"


@pytest.mark.parametrize("table", TABLES, ids=IDS)
def test_row_level_security_is_enabled_and_forced(
    table: Table, urls: StackUrls, migrated: None
) -> None:
    with as_owner(urls) as conn:
        enabled, forced = conn.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = to_regclass(%s)",
            (f"public.{table.name}",),
        ).fetchone() or (False, False)
    assert enabled and forced, f"{table.name}: enabled={enabled}, forced={forced}"


@pytest.mark.parametrize("table", TABLES, ids=IDS)
def test_app_role_privileges_match_the_declaration(
    table: Table, urls: StackUrls, migrated: None
) -> None:
    def has(privilege: str) -> bool:
        with as_owner(urls) as conn:
            value = scalar(conn, "SELECT has_table_privilege(%s, %s, %s)",
                           (APP_ROLE, f"public.{table.name}", privilege))  # fmt: skip
        return bool(value)

    assert has("SELECT")
    assert has("DELETE") == table.app_may_delete
    assert not has("TRUNCATE") and not has("REFERENCES") and not has("TRIGGER")
    if table.kind is TableKind.CATALOGUE:
        assert not has("INSERT") and not has("UPDATE")
    if table.kind is TableKind.APPEND_ONLY:
        assert has("INSERT") and not has("UPDATE")


# ----------------------------------------------------------------------------- reading


@pytest.mark.parametrize("table", TABLES, ids=IDS)
def test_a_row_is_visible_only_inside_its_own_organisation(
    table: Table, urls: StackUrls, tenants: tuple[Tenant, Tenant]
) -> None:
    a, b = tenants
    row = a.rows[table.name]
    sql, params = count_sql(table), (row,)
    assert outcome(urls, str(a.id), sql, params) == 1  # positive control
    assert outcome(urls, str(b.id), sql, params) == 0
    assert outcome(urls, "", sql, params) == 0  # no organisation bound
    assert outcome(urls, str(uuid.uuid4()), sql, params) == 0  # unknown organisation
    # A malformed setting fails closed: an error, never rows.
    assert outcome(urls, "not-a-uuid", sql, params) in (0, INVALID_TEXT)
    assert outcome(urls, f"{a.id},{b.id}", sql, params) in (0, INVALID_TEXT)


@pytest.mark.parametrize("table", TABLES, ids=IDS)
def test_unfiltered_reads_return_only_own_rows(
    table: Table, urls: StackUrls, tenants: tuple[Tenant, Tenant]
) -> None:
    """An accidental query without a WHERE clause still cannot reach the other organisation."""
    a, b = tenants
    with app_txn(urls, str(b.id)) as conn:
        visible = {row[0] for row in conn.execute(f"SELECT id FROM {table.name}").fetchall()}
    assert a.rows[table.name] not in visible
    assert b.rows[table.name] in visible  # positive control


# ----------------------------------------------------------------------------- writing


@pytest.mark.parametrize("table", TABLES, ids=IDS)
def test_cannot_insert_rows_for_another_organisation(
    table: Table, urls: StackUrls, tenants: tuple[Tenant, Tenant]
) -> None:
    a, b = tenants
    target = uuid7() if table.name == "organizations" else a.id
    with as_owner(urls) as conn:
        sql, params = insert_for(table, target, a.admin_id, conn)
    if table.kind is TableKind.CATALOGUE:
        assert outcome(urls, str(target), sql, params) == INSUFFICIENT_PRIVILEGE  # read-only
    else:
        assert outcome(urls, str(target), sql, params) == 1  # positive control
    assert outcome(urls, str(b.id), sql, params) == INSUFFICIENT_PRIVILEGE
    assert outcome(urls, "", sql, params) == INSUFFICIENT_PRIVILEGE


@pytest.mark.parametrize("table", [t for t in TABLES if t.update_set], ids=lambda t: t.name)
def test_cannot_update_another_organisations_rows(
    table: Table, urls: StackUrls, tenants: tuple[Tenant, Tenant]
) -> None:
    a, b = tenants
    sql = f"UPDATE {table.name} SET {table.update_set} WHERE id = %s"
    params = (a.rows[table.name],)
    if table.kind is TableKind.CATALOGUE:
        assert outcome(urls, str(a.id), sql, params) == INSUFFICIENT_PRIVILEGE
    else:
        assert outcome(urls, str(a.id), sql, params) == 1  # positive control
    assert outcome(urls, str(b.id), sql, params) in (0, INSUFFICIENT_PRIVILEGE)
    assert outcome(urls, "", sql, params) in (0, INSUFFICIENT_PRIVILEGE)


@pytest.mark.parametrize("table", TABLES, ids=IDS)
def test_cannot_delete_another_organisations_rows(
    table: Table, urls: StackUrls, tenants: tuple[Tenant, Tenant]
) -> None:
    a, b = tenants
    sql = f"DELETE FROM {table.name} WHERE id = %s"
    params = (a.rows[table.name],)
    if table.app_may_delete:
        assert outcome(urls, str(a.id), sql, params) == 1  # positive control
        assert outcome(urls, str(b.id), sql, params) == 0
        assert outcome(urls, "", sql, params) == 0
    else:
        for setting in (str(a.id), str(b.id), ""):
            assert outcome(urls, setting, sql, params) == INSUFFICIENT_PRIVILEGE


@pytest.mark.parametrize(
    "table", [t for t in TABLES if t.kind is TableKind.TENANT and t.name != "organizations"],
    ids=lambda t: t.name,
)  # fmt: skip
def test_cannot_move_a_row_into_another_organisation(
    table: Table, urls: StackUrls, tenants: tuple[Tenant, Tenant]
) -> None:
    a, b = tenants
    sql = f"UPDATE {table.name} SET {table.org_column} = %s WHERE id = %s"
    assert outcome(urls, str(a.id), sql, (b.id, a.rows[table.name])) == INSUFFICIENT_PRIVILEGE
