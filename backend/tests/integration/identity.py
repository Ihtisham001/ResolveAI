"""Helpers for the P2-T1 identity/tenancy tests.

``as_app`` connects as the runtime app role (``resolveai_app``) and sets the organisation
transaction-locally, exactly like the application's ``after_begin`` hook (P1-T4). Everything
the tests create goes through that path, so RLS and grants apply as in production.
"""

import hashlib
import secrets
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import psycopg

from app.core.ids import uuid7
from tests.integration.conftest import StackUrls, libpq_dsn

# A syntactically valid Argon2id hash (not of any real password). Real hashing arrives in P2-T2.
FAKE_ARGON2ID = "$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHRzYWx0$" + "A" * 43

# Tenant tables and the column that holds the organisation.
TENANT_TABLES = {
    "organizations": "id",
    "users": "organization_id",
    "customers": "organization_id",
    "auth_sessions": "organization_id",
    "invitations": "organization_id",
    "audit_logs": "organization_id",
}


def token_hash() -> bytes:
    """SHA-256 of a fresh random 256-bit token, as the auth service will store it."""
    return hashlib.sha256(secrets.token_bytes(32)).digest()


@contextmanager
def as_app(urls: StackUrls, org: uuid.UUID | None) -> Iterator[psycopg.Connection]:
    """One transaction as the app role, scoped to ``org`` (or to no organisation)."""
    with psycopg.connect(libpq_dsn(urls.app_db)) as conn:
        conn.execute(
            "SELECT set_config('app.org_id', %s, true)", (str(org) if org is not None else "",)
        )
        yield conn


@contextmanager
def as_owner(urls: StackUrls, org: uuid.UUID | None = None) -> Iterator[psycopg.Connection]:
    with psycopg.connect(libpq_dsn(urls.owner_db)) as conn:
        conn.execute(
            "SELECT set_config('app.org_id', %s, true)", (str(org) if org is not None else "",)
        )
        yield conn


def scalar(conn: psycopg.Connection, sql: str, params: tuple[object, ...] = ()) -> object:
    row = conn.execute(sql, params).fetchone()
    return None if row is None else row[0]


def system_role(conn: psycopg.Connection, key: str) -> uuid.UUID:
    role = scalar(conn, "SELECT id FROM roles WHERE key = %s AND organization_id IS NULL", (key,))
    assert isinstance(role, uuid.UUID)
    return role


@dataclass(frozen=True)
class Org:
    id: uuid.UUID
    slug: str
    name: str
    admin_id: uuid.UUID
    customer_user_id: uuid.UUID
    customer_id: uuid.UUID
    session_id: uuid.UUID
    session_hash: bytes
    invitation_id: uuid.UUID
    invitation_hash: bytes
    audit_id: uuid.UUID


def create_org(urls: StackUrls, label: str = "org") -> Org:
    """Create an organisation with one row in every tenant table, as the app role would."""
    org = uuid7()
    slug = f"{label}-{secrets.token_hex(6)}"
    name = f"{label.title()} Ltd"
    admin, customer_user, customer = uuid7(), uuid7(), uuid7()
    session, invitation, audit = uuid7(), uuid7(), uuid7()
    session_hash, invitation_hash = token_hash(), token_hash()
    with as_app(urls, org) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)", (org, name, slug)
        )
        conn.execute(
            "INSERT INTO users (id, organization_id, email, password_hash, full_name, role_id) "
            "VALUES (%s, %s, %s, %s, 'Ada Admin', %s), (%s, %s, %s, %s, 'Cara Customer', %s)",
            (
                *(admin, org, f"admin@{slug}.test", FAKE_ARGON2ID, system_role(conn, "admin")),
                *(customer_user, org, "cara@example.test", FAKE_ARGON2ID),
                system_role(conn, "customer"),
            ),
        )
        conn.execute(
            "INSERT INTO customers (id, organization_id, user_id, email, full_name) "
            "VALUES (%s, %s, %s, 'cara@example.test', 'Cara Customer')",
            (customer, org, customer_user),
        )
        conn.execute(
            "INSERT INTO auth_sessions (id, organization_id, user_id, refresh_token_hash, "
            "family_id, expires_at) VALUES (%s, %s, %s, %s, %s, now() + interval '30 days')",
            (session, org, admin, session_hash, uuid7()),
        )
        conn.execute(
            "INSERT INTO invitations (id, organization_id, email, role_id, token_hash, "
            "invited_by, expires_at) VALUES (%s, %s, 'new.agent@example.test', %s, %s, %s, "
            "now() + interval '72 hours')",
            (invitation, org, system_role(conn, "agent"), invitation_hash, admin),
        )
        conn.execute(
            "INSERT INTO audit_logs (id, organization_id, actor_user_id, action, entity_type, "
            "entity_id) VALUES (%s, %s, %s, 'user_invited', 'invitation', %s)",
            (audit, org, admin, invitation),
        )
    return Org(
        org,
        slug,
        name,
        admin,
        customer_user,
        customer,
        session,
        session_hash,
        invitation,
        invitation_hash,
        audit,
    )


def row_ids(org: Org) -> dict[str, uuid.UUID]:
    """One row id per tenant table."""
    return {
        "organizations": org.id,
        "users": org.admin_id,
        "customers": org.customer_id,
        "auth_sessions": org.session_id,
        "invitations": org.invitation_id,
        "audit_logs": org.audit_id,
    }
