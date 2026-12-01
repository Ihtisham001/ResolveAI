"""P2-T1 organisation isolation on the real identity tables.

Every test here is an attempt by organisation B (or by a session with no organisation) to read or
change organisation A's data. Success within one organisation is only checked as a control.
"""

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import errors
from sqlalchemy import select, text

from app.core.database import Database
from app.core.ids import uuid7
from app.core.tenancy import bind_tenant
from app.modules.organizations.models import Organization
from app.modules.users.models import User
from tests.integration.conftest import StackUrls
from tests.integration.identity import (
    FAKE_ARGON2ID,
    TENANT_TABLES,
    Org,
    as_app,
    as_owner,
    create_org,
    row_ids,
    scalar,
    system_role,
    token_hash,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def orgs(urls: StackUrls, migrated: None) -> Iterator[tuple[Org, Org]]:
    yield create_org(urls, "alpha"), create_org(urls, "beta")


def count_rows(conn: psycopg.Connection, table: str, row_id: uuid.UUID) -> int:
    value = scalar(conn, f"SELECT count(*) FROM {table} WHERE id = %s", (row_id,))
    assert isinstance(value, int)
    return value


# ------------------------------------------------------------------------------------- reads


@pytest.mark.parametrize("table", TENANT_TABLES)
def test_organisation_sees_only_its_own_rows(
    urls: StackUrls, orgs: tuple[Org, Org], table: str
) -> None:
    a, b = orgs
    column = TENANT_TABLES[table]
    with as_app(urls, b.id) as conn:
        owners = {row[0] for row in conn.execute(f"SELECT {column} FROM {table}")}
        assert owners == {b.id}  # control: B sees its own rows, and only those
        assert count_rows(conn, table, row_ids(a)[table]) == 0


@pytest.mark.parametrize("table", TENANT_TABLES)
def test_no_organisation_context_sees_nothing(
    urls: StackUrls, orgs: tuple[Org, Org], table: str
) -> None:
    with as_app(urls, None) as conn:
        assert scalar(conn, f"SELECT count(*) FROM {table}") == 0


def test_lookup_by_natural_keys_does_not_cross_organisations(
    urls: StackUrls, orgs: tuple[Org, Org]
) -> None:
    a, b = orgs
    with as_app(urls, b.id) as conn:
        assert (
            conn.execute("SELECT 1 FROM organizations WHERE slug = %s", (a.slug,)).fetchall() == []
        )
        assert (
            conn.execute(
                "SELECT 1 FROM users WHERE email = %s", (f"admin@{a.slug}.test",)
            ).fetchall()
            == []
        )
        assert (
            conn.execute(
                "SELECT 1 FROM auth_sessions WHERE refresh_token_hash = %s", (a.session_hash,)
            ).fetchall()
            == []
        )
        assert (
            conn.execute(
                "SELECT 1 FROM invitations WHERE token_hash = %s", (a.invitation_hash,)
            ).fetchall()
            == []
        )


# ----------------------------------------------------------------------------------- inserts


def insert_for(table: str, target: Org, conn: psycopg.Connection) -> None:
    """Insert a row that claims to belong to ``target``."""
    org = target.id
    statements: dict[str, tuple[str, tuple[object, ...]]] = {
        "organizations": (
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'X', %s)",
            (org, f"x-{uuid.uuid4().hex[:8]}"),
        ),
        "users": (
            "INSERT INTO users (id, organization_id, email, password_hash, full_name, role_id) "
            "VALUES (%s, %s, 'intruder@example.test', %s, 'Intruder', %s)",
            (uuid7(), org, FAKE_ARGON2ID, system_role(conn, "admin")),
        ),
        "customers": (
            "INSERT INTO customers (id, organization_id, email) "
            "VALUES (%s, %s, 'intruder@example.test')",
            (uuid7(), org),
        ),
        "auth_sessions": (
            "INSERT INTO auth_sessions (id, organization_id, user_id, refresh_token_hash, "
            "family_id, expires_at) VALUES (%s, %s, %s, %s, %s, now() + interval '1 day')",
            (uuid7(), org, target.admin_id, token_hash(), uuid7()),
        ),
        "invitations": (
            "INSERT INTO invitations (id, organization_id, email, role_id, token_hash, "
            "invited_by, expires_at) VALUES (%s, %s, 'x@example.test', %s, %s, %s, "
            "now() + interval '1 day')",
            (uuid7(), org, system_role(conn, "admin"), token_hash(), target.admin_id),
        ),
        "audit_logs": (
            "INSERT INTO audit_logs (id, organization_id, action) VALUES (%s, %s, 'forged_event')",
            (uuid7(), org),
        ),
    }
    sql, params = statements[table]
    conn.execute(sql, params)


@pytest.mark.parametrize("table", TENANT_TABLES)
def test_cannot_insert_rows_for_another_organisation(
    urls: StackUrls, orgs: tuple[Org, Org], table: str
) -> None:
    a, b = orgs
    with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):  # noqa: SIM117
        with as_app(urls, b.id) as conn:
            insert_for(table, a, conn)


@pytest.mark.parametrize("table", TENANT_TABLES)
def test_cannot_insert_tenant_rows_without_organisation_context(
    urls: StackUrls, orgs: tuple[Org, Org], table: str
) -> None:
    a, _ = orgs
    with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):  # noqa: SIM117
        with as_app(urls, None) as conn:
            insert_for(table, a, conn)


# ------------------------------------------------------------------------- updates / deletes

UPDATES = {
    "organizations": "UPDATE organizations SET name = 'Hijacked' WHERE id = %s",
    "users": "UPDATE users SET full_name = 'Hijacked', status = 'disabled' WHERE id = %s",
    "customers": "UPDATE customers SET full_name = 'Hijacked' WHERE id = %s",
    "auth_sessions": "UPDATE auth_sessions SET revoked_at = now() WHERE id = %s",
    "invitations": "UPDATE invitations SET expires_at = now() + interval '1 year' WHERE id = %s",
}


@pytest.mark.parametrize("table", UPDATES)
def test_cannot_update_another_organisations_rows(
    urls: StackUrls, orgs: tuple[Org, Org], table: str
) -> None:
    a, b = orgs
    target = row_ids(a)[table]
    with as_app(urls, b.id) as conn:
        assert conn.execute(UPDATES[table], (target,)).rowcount == 0
    with as_app(urls, a.id) as conn:  # A's row is untouched
        row = conn.execute(f"SELECT * FROM {table} WHERE id = %s", (target,)).fetchone()
        assert row is not None
        assert "Hijacked" not in row


@pytest.mark.parametrize("table", ["customers", "auth_sessions", "invitations"])
def test_cannot_delete_another_organisations_rows(
    urls: StackUrls, orgs: tuple[Org, Org], table: str
) -> None:
    a, b = orgs
    target = row_ids(a)[table]
    with as_app(urls, b.id) as conn:
        assert conn.execute(f"DELETE FROM {table} WHERE id = %s", (target,)).rowcount == 0
    with as_app(urls, a.id) as conn:
        assert count_rows(conn, table, target) == 1


@pytest.mark.parametrize("table", ["users", "customers", "auth_sessions", "invitations"])
def test_cannot_move_own_rows_into_another_organisation(
    urls: StackUrls, orgs: tuple[Org, Org], table: str
) -> None:
    a, b = orgs
    with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):  # noqa: SIM117
        with as_app(urls, a.id) as conn:
            conn.execute(
                f"UPDATE {table} SET organization_id = %s WHERE id = %s",
                (b.id, row_ids(a)[table]),
            )


# --------------------------------------------------------------- cross-organisation references


@pytest.mark.parametrize(
    ("sql", "params_for"),
    [
        (
            "INSERT INTO customers (id, organization_id, user_id, email) "
            "VALUES (%s, %s, %s, 'link@example.test')",
            lambda a, b: (uuid7(), b.id, a.admin_id),  # a user with no customer row yet
        ),
        (
            "INSERT INTO auth_sessions (id, organization_id, user_id, refresh_token_hash, "
            "family_id, expires_at) VALUES (%s, %s, %s, %s, %s, now() + interval '1 day')",
            lambda a, b: (uuid7(), b.id, a.admin_id, token_hash(), uuid7()),
        ),
        (
            "INSERT INTO audit_logs (id, organization_id, actor_user_id, action) "
            "VALUES (%s, %s, %s, 'impersonation')",
            lambda a, b: (uuid7(), b.id, a.admin_id),
        ),
    ],
    ids=["customer-user", "session-user", "audit-actor"],
)
def test_composite_foreign_keys_reject_users_of_another_organisation(
    urls: StackUrls, orgs: tuple[Org, Org], sql: str, params_for: object
) -> None:
    a, b = orgs
    assert callable(params_for)
    with pytest.raises(errors.ForeignKeyViolation):  # noqa: SIM117
        with as_app(urls, b.id) as conn:
            conn.execute(sql, params_for(a, b))


def test_invitation_cannot_name_an_inviter_from_another_organisation(
    urls: StackUrls, orgs: tuple[Org, Org]
) -> None:
    a, b = orgs
    with pytest.raises(errors.ForeignKeyViolation):  # noqa: SIM117
        with as_app(urls, b.id) as conn:
            conn.execute(
                "INSERT INTO invitations (id, organization_id, email, role_id, token_hash, "
                "invited_by, expires_at) VALUES (%s, %s, 'x@example.test', %s, %s, %s, "
                "now() + interval '1 day')",
                (uuid7(), b.id, system_role(conn, "agent"), token_hash(), a.admin_id),
            )


# --------------------------------------------------------------------------------------- RBAC


@pytest.fixture
def alpha_custom_role(urls: StackUrls, orgs: tuple[Org, Org]) -> uuid.UUID:
    """A custom role of organisation A (only migrations/the owner may create roles)."""
    a, _ = orgs
    role = uuid7()
    with as_owner(urls) as conn:
        conn.execute(
            "INSERT INTO roles (id, organization_id, key, name) VALUES (%s, %s, 'auditor', 'Aud')",
            (role, a.id),
        )
        conn.execute(
            "INSERT INTO role_permissions (role_id, permission_id) "
            "SELECT %s, id FROM permissions WHERE key = 'audit.view'",
            (role,),
        )
    return role


def test_custom_roles_are_visible_only_to_their_organisation(
    urls: StackUrls, orgs: tuple[Org, Org], alpha_custom_role: uuid.UUID
) -> None:
    a, b = orgs
    with as_app(urls, b.id) as conn:
        keys = {row[0] for row in conn.execute("SELECT key FROM roles")}
        assert keys == {"customer", "agent", "admin"}
        assert (
            scalar(
                conn,
                "SELECT count(*) FROM role_permissions WHERE role_id = %s",
                (alpha_custom_role,),
            )
            == 0
        )
    with as_app(urls, a.id) as conn:  # control
        assert (
            scalar(conn, "SELECT key FROM roles WHERE id = %s", (alpha_custom_role,)) == "auditor"
        )
        assert (
            scalar(
                conn,
                "SELECT count(*) FROM role_permissions WHERE role_id = %s",
                (alpha_custom_role,),
            )
            == 1
        )


def test_cannot_assign_another_organisations_role(
    urls: StackUrls, orgs: tuple[Org, Org], alpha_custom_role: uuid.UUID
) -> None:
    _, b = orgs
    with pytest.raises(errors.ForeignKeyViolation, match="role is not available"):  # noqa: SIM117
        with as_app(urls, b.id) as conn:
            conn.execute(
                "UPDATE users SET role_id = %s WHERE id = %s", (alpha_custom_role, b.admin_id)
            )
    with pytest.raises(errors.ForeignKeyViolation, match="role is not available"):  # noqa: SIM117
        with as_app(urls, b.id) as conn:
            conn.execute(
                "INSERT INTO invitations (id, organization_id, email, role_id, token_hash, "
                "invited_by, expires_at) VALUES (%s, %s, 'x@example.test', %s, %s, %s, "
                "now() + interval '1 day')",
                (uuid7(), b.id, alpha_custom_role, token_hash(), b.admin_id),
            )


def test_role_check_does_not_depend_on_row_visibility(
    urls: StackUrls, orgs: tuple[Org, Org], alpha_custom_role: uuid.UUID
) -> None:
    """Under the app role another organisation's role is simply invisible. The owner sees every
    role, so this exercises the trigger's explicit organisation comparison on a temporary table."""
    a, b = orgs
    with as_owner(urls) as conn:
        conn.execute("CREATE TEMP TABLE role_probe (organization_id uuid, role_id uuid)")
        conn.execute(
            "CREATE TRIGGER enforce_role_in_organization BEFORE INSERT ON role_probe "
            "FOR EACH ROW EXECUTE FUNCTION enforce_role_in_organization()"
        )
        conn.execute("INSERT INTO role_probe VALUES (%s, %s)", (a.id, alpha_custom_role))
        conn.execute("INSERT INTO role_probe VALUES (%s, %s)", (b.id, system_role(conn, "agent")))
        with pytest.raises(errors.ForeignKeyViolation, match="role is not available"):
            conn.execute("INSERT INTO role_probe VALUES (%s, %s)", (b.id, alpha_custom_role))


def test_own_custom_role_can_be_assigned(
    urls: StackUrls, orgs: tuple[Org, Org], alpha_custom_role: uuid.UUID
) -> None:
    a, _ = orgs
    with as_app(urls, a.id) as conn:
        conn.execute("UPDATE users SET role_id = %s WHERE id = %s", (alpha_custom_role, a.admin_id))


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO permissions (id, key, description) VALUES (gen_random_uuid(), 'x.y', 'x')",
        "UPDATE permissions SET description = 'x'",
        "DELETE FROM permissions",
        "INSERT INTO roles (id, organization_id, key, name) "
        "VALUES (gen_random_uuid(), NULL, 'x1', 'x')",
        "UPDATE roles SET name = 'x'",
        "DELETE FROM roles",
        "INSERT INTO role_permissions SELECT r.id, p.id FROM roles r, permissions p LIMIT 1",
        "DELETE FROM role_permissions",
    ],
)
def test_app_role_cannot_change_the_rbac_catalogue(
    urls: StackUrls, orgs: tuple[Org, Org], sql: str
) -> None:
    a, _ = orgs
    with pytest.raises(errors.InsufficientPrivilege, match="permission denied"):  # noqa: SIM117
        with as_app(urls, a.id) as conn:
            conn.execute(sql)


@pytest.mark.parametrize("table", ["organizations", "users"])
def test_app_role_cannot_hard_delete_organisations_or_users(
    urls: StackUrls, orgs: tuple[Org, Org], table: str
) -> None:
    a, _ = orgs
    with pytest.raises(errors.InsufficientPrivilege, match="permission denied"):  # noqa: SIM117
        with as_app(urls, a.id) as conn:
            conn.execute(f"DELETE FROM {table} WHERE id = %s", (row_ids(a)[table],))


# ------------------------------------------------------------- pooled connections (ORM path)


@pytest.mark.anyio
async def test_reused_connection_never_keeps_another_organisations_scope(
    urls: StackUrls, orgs: tuple[Org, Org], single_connection_db: Database
) -> None:
    """Same server connection for every session (pool of one): A, then none, then B."""
    a, b = orgs
    pids: set[int] = set()

    async def visible_user_orgs(org: uuid.UUID | None) -> set[uuid.UUID]:
        async with single_connection_db.sessionmaker() as session:
            if org is not None:
                bind_tenant(session, org)
            pids.add((await session.execute(text("SELECT pg_backend_pid()"))).scalar_one())
            return set((await session.execute(select(User.organization_id))).scalars())

    assert await visible_user_orgs(a.id) == {a.id}
    assert await visible_user_orgs(None) == set()
    assert await visible_user_orgs(b.id) == {b.id}
    assert len(pids) == 1, "the test must reuse one connection to be meaningful"


@pytest.mark.anyio
async def test_orm_writes_are_scoped_and_use_uuid7(urls: StackUrls, database: Database) -> None:
    org_id = uuid7()
    async with database.sessionmaker() as session:
        bind_tenant(session, org_id)
        organization = Organization(id=org_id, name="Orm Co", slug=f"orm-{uuid.uuid4().hex[:8]}")
        session.add(organization)
        await session.flush()
        role = (
            await session.execute(text("SELECT id FROM roles WHERE key = 'admin'"))
        ).scalar_one()
        user = User(
            organization_id=org_id,
            email="Owner@Orm.Test",
            password_hash=FAKE_ARGON2ID,
            full_name="Orm Owner",
            role_id=role,
        )
        session.add(user)
        await session.commit()
    assert user.id.version == 7
    async with database.sessionmaker() as session:
        bind_tenant(session, org_id)
        stored = (
            await session.execute(select(User).where(User.email == "owner@orm.test"))
        ).scalar_one()  # citext: case-insensitive match
        assert stored.permissions_version == 1
        assert stored.status == "active"
        assert stored.created_at.tzinfo is not None
