"""P2-T1 schema structure: RLS coverage, policies, privileges, seeds, migration cycle, drift."""

from collections.abc import Iterator

import psycopg
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine

import app.models
from tests.integration.conftest import StackUrls, alembic_config, libpq_dsn
from tests.integration.identity import as_owner

pytestmark = pytest.mark.integration

IDENTITY_TABLES = {
    "organizations",
    "permissions",
    "roles",
    "role_permissions",
    "users",
    "customers",
    "auth_sessions",
    "invitations",
    "audit_logs",
}
# Fixtures of older tests; not part of any migration.
TEST_ONLY_TABLES = {"_tenant_probe", "_log_probe"}


@pytest.fixture
def owner(urls: StackUrls, migrated: None) -> Iterator[psycopg.Connection]:
    with as_owner(urls) as conn:
        yield conn


# --------------------------------------------------------------------------- RLS coverage


def test_every_table_with_an_organisation_column_has_forced_rls(
    owner: psycopg.Connection,
) -> None:
    """Guard for every future migration (NFR-2): no tenant table without forced RLS."""
    rows = owner.execute(
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'r' AND EXISTS ("
        "  SELECT 1 FROM information_schema.columns col WHERE col.table_schema = 'public'"
        "  AND col.table_name = c.relname AND col.column_name = 'organization_id')"
    ).fetchall()
    tables = {name for name, _, _ in rows} - TEST_ONLY_TABLES
    assert tables >= {"roles", "users", "customers", "auth_sessions", "invitations", "audit_logs"}
    unprotected = [name for name, enabled, forced in rows if not (enabled and forced)]
    assert unprotected == []


def test_rls_flags_on_identity_tables(owner: psycopg.Connection) -> None:
    flags = dict(
        (name, (enabled, forced))
        for name, enabled, forced in owner.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname = ANY(%s)",
            (sorted(IDENTITY_TABLES),),
        ).fetchall()
    )
    expected = {table: (True, True) for table in IDENTITY_TABLES}
    expected["permissions"] = (False, False)  # global catalogue, read-only for the app
    assert flags == expected


def test_policies_are_exactly_the_reviewed_set(owner: psycopg.Connection) -> None:
    policies = {
        (table, name, command, tuple(sorted(roles)))
        for table, name, command, roles in owner.execute(
            "SELECT tablename, policyname, cmd, roles::text[] FROM pg_policies "
            "WHERE tablename = ANY(%s)",
            (sorted(IDENTITY_TABLES),),
        ).fetchall()
    }
    public, owner_only = ("public",), ("resolveai_owner",)
    assert policies == {
        ("organizations", "tenant_isolation", "ALL", public),
        ("users", "tenant_isolation", "ALL", public),
        ("customers", "tenant_isolation", "ALL", public),
        ("auth_sessions", "tenant_isolation", "ALL", public),
        ("invitations", "tenant_isolation", "ALL", public),
        ("roles", "visible_roles", "SELECT", public),
        ("role_permissions", "visible_role_permissions", "SELECT", public),
        ("roles", "maintained_by_migrations", "ALL", owner_only),
        ("role_permissions", "maintained_by_migrations", "ALL", owner_only),
        ("audit_logs", "read_own_organization", "SELECT", public),
        ("audit_logs", "append_own_organization_or_preauth", "INSERT", public),
        ("organizations", "owner_resolver_lookup", "SELECT", owner_only),
        ("auth_sessions", "owner_resolver_lookup", "SELECT", owner_only),
        ("invitations", "owner_resolver_lookup", "SELECT", owner_only),
    }


def test_tenant_policies_use_the_transaction_local_setting(owner: psycopg.Connection) -> None:
    rows = owner.execute(
        "SELECT tablename, qual, with_check FROM pg_policies WHERE policyname = 'tenant_isolation' "
        "AND tablename = ANY(%s)",
        (sorted(IDENTITY_TABLES),),
    ).fetchall()
    assert len(rows) == 5
    for table, qual, with_check in rows:
        assert "current_setting('app.org_id'::text, true)" in qual, table
        assert qual == with_check, table  # reads and writes are scoped identically


# ----------------------------------------------------------------------------- privileges

PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
EXPECTED_APP_PRIVILEGES = {
    "organizations": {"SELECT", "INSERT", "UPDATE"},
    "permissions": {"SELECT"},
    "roles": {"SELECT"},
    "role_permissions": {"SELECT"},
    "users": {"SELECT", "INSERT", "UPDATE"},
    "customers": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "auth_sessions": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "invitations": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "audit_logs": {"SELECT", "INSERT"},
}


def test_app_role_privileges_are_least_privilege(owner: psycopg.Connection) -> None:
    actual = {
        table: {
            privilege
            for privilege in PRIVILEGES
            if owner.execute(
                "SELECT has_table_privilege('resolveai_app', %s, %s)", (table, privilege)
            ).fetchone()
            == (True,)
        }
        for table in IDENTITY_TABLES
    }
    assert actual == EXPECTED_APP_PRIVILEGES


def test_identity_objects_are_owned_by_the_owner_role(owner: psycopg.Connection) -> None:
    owners = {
        row[0]
        for row in owner.execute(
            "SELECT tableowner FROM pg_tables WHERE tablename = ANY(%s)",
            (sorted(IDENTITY_TABLES),),
        )
    }
    assert owners == {"resolveai_owner"}


# ---------------------------------------------------------------------------------- seeds

# SECURITY_DESIGN.md §3, written out independently of the migration.
MATRIX = {
    "customer": {"tickets.create", "tickets.read.own"},
    "agent": {
        "tickets.read.all",
        "tickets.update",
        "tickets.assign.self",
        "tickets.escalate",
        "messages.internal",
        "ai.view",
        "ai.suggest_reply",
        "kb.read",
    },
}
MATRIX["admin"] = MATRIX["agent"] | {
    "tickets.assign.any",
    "kb.manage",
    "analytics.view",
    "insights.view",
    "users.manage",
    "settings.manage",
    "imports.manage",
    "audit.view",
    "ml.view",
}


def test_permission_catalogue_and_system_roles_match_the_security_design(
    owner: psycopg.Connection,
) -> None:
    permissions = {row[0] for row in owner.execute("SELECT key FROM permissions")}
    assert permissions == set().union(*MATRIX.values())

    roles = owner.execute(
        "SELECT key, is_system, organization_id FROM roles WHERE organization_id IS NULL"
    ).fetchall()
    assert sorted(roles) == [("admin", True, None), ("agent", True, None), ("customer", True, None)]

    granted: dict[str, set[str]] = {}
    for role, permission in owner.execute(
        "SELECT r.key, p.key FROM role_permissions rp JOIN roles r ON r.id = rp.role_id "
        "JOIN permissions p ON p.id = rp.permission_id WHERE r.organization_id IS NULL"
    ):
        granted.setdefault(role, set()).add(permission)
    assert granted == MATRIX


def test_seeded_ids_are_uuid7(owner: psycopg.Connection) -> None:
    for table in ("permissions", "roles"):
        versions = {row[0].version for row in owner.execute(f"SELECT id FROM {table}")}
        assert versions == {7}, table


def test_system_role_flag_must_match_shared_scope(owner: psycopg.Connection) -> None:
    with pytest.raises(psycopg.errors.CheckViolation, match="system_roles_are_shared"):
        owner.execute(
            "INSERT INTO roles (id, organization_id, key, name, is_system) "
            "VALUES (gen_random_uuid(), NULL, 'fake_system', 'X', false)"
        )


# ------------------------------------------------------------------------- migration cycle


def identity_objects(urls: StackUrls) -> tuple[set[str], set[str]]:
    with psycopg.connect(libpq_dsn(urls.owner_db)) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' AND tablename = ANY(%s)",
                (sorted(IDENTITY_TABLES),),
            )
        }
        functions = {
            row[0]
            for row in conn.execute(
                "SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' AND proname = ANY(%s)",
                (
                    [
                        "set_updated_at",
                        "enforce_role_in_organization",
                        "reject_audit_log_change",
                        "auth_resolve_organization",
                        "auth_resolve_session_organization",
                        "auth_resolve_invitation_organization",
                    ],
                ),
            )
        }
    return tables, functions


def test_downgrade_to_baseline_removes_everything_and_upgrade_restores_it(
    urls: StackUrls, migrated: None
) -> None:
    config = alembic_config(urls.owner_db)
    try:
        command.downgrade(config, "0001")
        assert identity_objects(urls) == (set(), set())
        command.upgrade(config, "head")
        tables, functions = identity_objects(urls)
        assert tables == IDENTITY_TABLES
        assert len(functions) == 6
    finally:
        command.upgrade(config, "head")


def test_orm_models_match_the_migrated_schema(urls: StackUrls, migrated: None) -> None:
    """Autogenerate finds no difference between app.models and the database (no drift)."""
    engine = create_engine(urls.owner_db)
    try:
        with engine.connect() as conn:
            context = MigrationContext.configure(
                conn,
                opts={
                    "compare_type": True,
                    "include_name": lambda name, kind, _parent: (
                        not (kind == "table" and name in TEST_ONLY_TABLES | {"alembic_version"})
                    ),
                },
            )
            diff = compare_metadata(context, app.models.Base.metadata)
    finally:
        engine.dispose()
    assert diff == []
