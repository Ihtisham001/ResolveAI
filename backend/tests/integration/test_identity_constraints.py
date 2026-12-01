"""P2-T1 constraints: formats, uniqueness, secret storage, audit-log integrity, resolvers."""

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import errors

from app.core.ids import uuid7
from tests.integration.conftest import StackUrls
from tests.integration.identity import (
    FAKE_ARGON2ID,
    Org,
    as_app,
    as_owner,
    create_org,
    scalar,
    system_role,
    token_hash,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def org(urls: StackUrls, migrated: None) -> Iterator[Org]:
    yield create_org(urls, "gamma")


def insert_user(conn: psycopg.Connection, org: Org, **overrides: object) -> uuid.UUID:
    values: dict[str, object] = {
        "id": uuid7(),
        "organization_id": org.id,
        "email": f"{uuid.uuid4().hex[:10]}@example.test",
        "password_hash": FAKE_ARGON2ID,
        "full_name": "Test User",
        "role_id": system_role(conn, "agent"),
        **overrides,
    }
    columns = ", ".join(values)
    placeholders = ", ".join(["%s"] * len(values))
    conn.execute(f"INSERT INTO users ({columns}) VALUES ({placeholders})", tuple(values.values()))
    user_id = values["id"]
    assert isinstance(user_id, uuid.UUID)
    return user_id


# ------------------------------------------------------------------------------ organisations


@pytest.mark.parametrize("slug", ["ab", "Acme", "acme corp", "acme_corp", "a" * 41, "acmé"])
def test_invalid_slugs_are_rejected(urls: StackUrls, migrated: None, slug: str) -> None:
    org_id = uuid7()
    with pytest.raises(errors.CheckViolation, match="slug_format"):  # noqa: SIM117
        with as_app(urls, org_id) as conn:
            conn.execute(
                "INSERT INTO organizations (id, name, slug) VALUES (%s, 'X', %s)", (org_id, slug)
            )


def test_slug_is_unique_case_insensitively(urls: StackUrls, org: Org) -> None:
    other = uuid7()
    with pytest.raises(errors.UniqueViolation):  # noqa: SIM117
        with as_app(urls, other) as conn:
            # citext + the lowercase-only check: stored slugs are lowercase; a differently-cased
            # duplicate cannot even be stored, and an identical one hits the unique constraint.
            conn.execute(
                "INSERT INTO organizations (id, name, slug) VALUES (%s, 'X', %s)", (other, org.slug)
            )


@pytest.mark.parametrize("settings", ["[]", '"text"', "1"])
def test_organisation_settings_must_be_an_object(
    urls: StackUrls, migrated: None, settings: str
) -> None:
    org_id = uuid7()
    with pytest.raises(errors.CheckViolation, match="settings_is_object"):  # noqa: SIM117
        with as_app(urls, org_id) as conn:
            conn.execute(
                "INSERT INTO organizations (id, name, slug, settings) VALUES (%s, 'X', %s, %s)",
                (org_id, f"s-{uuid.uuid4().hex[:8]}", settings),
            )


def test_updated_at_is_maintained_by_the_database(urls: StackUrls, org: Org) -> None:
    with as_app(urls, org.id) as conn:
        before = scalar(conn, "SELECT updated_at FROM users WHERE id = %s", (org.admin_id,))
    with as_app(urls, org.id) as conn:
        conn.execute("UPDATE users SET full_name = 'Renamed' WHERE id = %s", (org.admin_id,))
        after = scalar(conn, "SELECT updated_at FROM users WHERE id = %s", (org.admin_id,))
    assert isinstance(before, type(after))
    assert after > before  # type: ignore[operator]


# -------------------------------------------------------------------------------------- users


def test_email_is_unique_per_organisation_ignoring_case(urls: StackUrls, org: Org) -> None:
    with pytest.raises(errors.UniqueViolation, match="uq_users_organization_id_email"):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            insert_user(conn, org, email=f"ADMIN@{org.slug.upper()}.TEST")


def test_same_email_may_exist_in_another_organisation(urls: StackUrls, org: Org) -> None:
    other = create_org(urls, "delta")
    with as_app(urls, other.id) as conn:
        insert_user(conn, other, email=f"admin@{org.slug}.test")  # US-C1: separate accounts


@pytest.mark.parametrize(
    "password_hash",
    [
        "correct horse battery staple",
        "$2b$12$abcdefghijklmnopqrstuuJ5o9eZ1f4yq0Q9mT9r8ZcZ6r1bq1y",  # bcrypt
        "$argon2i$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA",  # argon2i, not argon2id
        "$argon2id$",
    ],
    ids=["plaintext", "bcrypt", "argon2i", "truncated"],
)
def test_only_argon2id_password_hashes_can_be_stored(
    urls: StackUrls, org: Org, password_hash: str
) -> None:
    with pytest.raises(errors.CheckViolation, match="password_hash_is_argon2id"):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            insert_user(conn, org, password_hash=password_hash)


@pytest.mark.parametrize(
    ("column", "value", "constraint"),
    [
        ("status", "deleted", "status_valid"),
        ("failed_login_count", -1, "failed_login_count_non_negative"),
        ("permissions_version", 0, "permissions_version_positive"),
        ("email", "not-an-email", "email_format"),
        ("full_name", "   ", "full_name_length"),
    ],
)
def test_user_checks(
    urls: StackUrls, org: Org, column: str, value: object, constraint: str
) -> None:
    with pytest.raises(errors.CheckViolation, match=constraint):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            insert_user(conn, org, **{column: value})


def test_user_defaults(urls: StackUrls, org: Org) -> None:
    with as_app(urls, org.id) as conn:
        row = conn.execute(
            "SELECT status, failed_login_count, permissions_version, locked_until "
            "FROM users WHERE id = %s",
            (org.admin_id,),
        ).fetchone()
    assert row == ("active", 0, 1, None)


# ---------------------------------------------------------------------------------- customers


def test_customer_must_be_identifiable(urls: StackUrls, org: Org) -> None:
    with pytest.raises(errors.CheckViolation, match="identifiable"):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            conn.execute(
                "INSERT INTO customers (id, organization_id, full_name) VALUES (%s, %s, 'Anon')",
                (uuid7(), org.id),
            )


def test_imported_customer_without_email_or_login_is_allowed(urls: StackUrls, org: Org) -> None:
    with as_app(urls, org.id) as conn:
        conn.execute(
            "INSERT INTO customers (id, organization_id, external_ref) VALUES (%s, %s, 'CRM-1')",
            (uuid7(), org.id),
        )


@pytest.mark.parametrize(
    ("sql_tail", "constraint"),
    [
        (
            "(id, organization_id, email) VALUES (%s, %s, 'CARA@example.test')",
            "organization_id_email",
        ),
        ("(id, organization_id, user_id, email) VALUES (%s, %s, %s, 'x2@example.test')", "user_id"),
    ],
    ids=["email", "user-link"],
)
def test_customer_uniqueness(urls: StackUrls, org: Org, sql_tail: str, constraint: str) -> None:
    params: tuple[object, ...] = (uuid7(), org.id)
    if "user_id" in sql_tail:
        params = (*params, org.customer_user_id)
    with pytest.raises(errors.UniqueViolation, match=constraint):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            conn.execute(f"INSERT INTO customers {sql_tail}", params)


# ---------------------------------------------------------------- sessions and invitations


@pytest.mark.parametrize(
    "value",
    [b"\x00" * 31, b"\x00" * 33, b"plaintext-refresh-token-value-123"],
    ids=["31-bytes", "33-bytes", "plaintext"],
)
def test_session_token_must_be_a_sha256_digest(urls: StackUrls, org: Org, value: bytes) -> None:
    with pytest.raises(errors.CheckViolation, match="refresh_token_hash_is_sha256"):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            conn.execute(
                "INSERT INTO auth_sessions (id, organization_id, user_id, refresh_token_hash, "
                "family_id, expires_at) VALUES (%s, %s, %s, %s, %s, now() + interval '1 day')",
                (uuid7(), org.id, org.admin_id, value, uuid7()),
            )


def test_invitation_token_must_be_a_sha256_digest(urls: StackUrls, org: Org) -> None:
    with pytest.raises(errors.CheckViolation, match="token_hash_is_sha256"):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            conn.execute(
                "INSERT INTO invitations (id, organization_id, email, role_id, token_hash, "
                "invited_by, expires_at) VALUES (%s, %s, 'i@example.test', %s, %s, %s, "
                "now() + interval '1 day')",
                (uuid7(), org.id, system_role(conn, "agent"), b"short", org.admin_id),
            )


def test_token_hashes_are_unique(urls: StackUrls, org: Org) -> None:
    with pytest.raises(errors.UniqueViolation, match="refresh_token_hash"):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            conn.execute(
                "INSERT INTO auth_sessions (id, organization_id, user_id, refresh_token_hash, "
                "family_id, expires_at) VALUES (%s, %s, %s, %s, %s, now() + interval '1 day')",
                (uuid7(), org.id, org.admin_id, org.session_hash, uuid7()),
            )


def test_tokens_are_stored_as_binary_digests_not_text(urls: StackUrls, migrated: None) -> None:
    with as_owner(urls) as conn:
        types = dict(
            conn.execute(
                "SELECT table_name || '.' || column_name, data_type "
                "FROM information_schema.columns "
                "WHERE column_name IN ('refresh_token_hash', 'token_hash', 'password_hash')"
            ).fetchall()
        )
    assert types == {
        "auth_sessions.refresh_token_hash": "bytea",
        "invitations.token_hash": "bytea",
        "users.password_hash": "text",  # Argon2id PHC string, format-checked
    }


def test_session_and_invitation_expiry_checks(urls: StackUrls, org: Org) -> None:
    with pytest.raises(errors.CheckViolation, match="expires_after_creation"):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            conn.execute(
                "INSERT INTO auth_sessions (id, organization_id, user_id, refresh_token_hash, "
                "family_id, expires_at) VALUES (%s, %s, %s, %s, %s, now() - interval '1 second')",
                (uuid7(), org.id, org.admin_id, token_hash(), uuid7()),
            )
    with pytest.raises(errors.CheckViolation, match="accepted_before_expiry"):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            conn.execute(
                "UPDATE invitations SET accepted_at = expires_at + interval '1 minute' "
                "WHERE id = %s",
                (org.invitation_id,),
            )


# ---------------------------------------------------------------------------------- audit log


def audit_insert(
    conn: psycopg.Connection, organization: uuid.UUID | None, **values: object
) -> uuid.UUID:
    row_id = uuid7()
    columns = {"id": row_id, "organization_id": organization, "action": "test_event", **values}
    conn.execute(
        f"INSERT INTO audit_logs ({', '.join(columns)}) "
        f"VALUES ({', '.join(['%s'] * len(columns))})",
        tuple(columns.values()),
    )
    return row_id


def test_preauth_events_can_be_written_but_never_read_by_the_app(urls: StackUrls, org: Org) -> None:
    with as_app(urls, None) as conn:
        row = audit_insert(conn, None, action="login_failed", ip="203.0.113.7")
    with as_app(urls, None) as conn:
        assert scalar(conn, "SELECT count(*) FROM audit_logs WHERE id = %s", (row,)) == 0
    with as_app(urls, org.id) as conn:
        assert scalar(conn, "SELECT count(*) FROM audit_logs WHERE id = %s", (row,)) == 0
        audit_insert(conn, None, action="login_failed")  # allowed from an org context too


@pytest.mark.parametrize(
    "sql",
    ["UPDATE audit_logs SET action = 'tampered'", "DELETE FROM audit_logs", "TRUNCATE audit_logs"],
)
def test_app_role_cannot_change_or_remove_audit_entries(
    urls: StackUrls, org: Org, sql: str
) -> None:
    with pytest.raises(errors.InsufficientPrivilege, match="permission denied"):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            conn.execute(sql)


AUDIT_TAMPERING = [
    "UPDATE audit_logs SET action = 'tampered' WHERE id = %s",
    "DELETE FROM audit_logs WHERE id = %s",
]


@pytest.mark.parametrize("sql", AUDIT_TAMPERING)
def test_owner_cannot_change_audit_entries_through_rls(urls: StackUrls, org: Org, sql: str) -> None:
    """Layer 1: no UPDATE/DELETE policies exist and RLS is forced, so even the owner (which can
    read the organisation's rows) changes nothing."""
    with as_owner(urls, org.id) as conn:
        assert scalar(conn, "SELECT count(*) FROM audit_logs WHERE id = %s", (org.audit_id,)) == 1
        assert conn.execute(sql, (org.audit_id,)).rowcount == 0
    with as_app(urls, org.id) as conn:
        assert scalar(conn, "SELECT action FROM audit_logs WHERE id = %s", (org.audit_id,)) == (
            "user_invited"
        )


@pytest.mark.parametrize("sql", AUDIT_TAMPERING)
def test_audit_trigger_blocks_changes_even_with_rls_switched_off(
    urls: StackUrls, org: Org, sql: str
) -> None:
    """Layer 2: if the owner removes FORCE (it owns the table), the trigger still refuses.
    The ALTER runs inside the same transaction and is rolled back."""
    with pytest.raises(errors.InsufficientPrivilege, match="append-only"):  # noqa: SIM117
        with as_owner(urls) as conn:
            conn.execute("ALTER TABLE audit_logs NO FORCE ROW LEVEL SECURITY")
            conn.execute(sql, (org.audit_id,))
    with pytest.raises(errors.InsufficientPrivilege, match="append-only"):  # noqa: SIM117
        with as_owner(urls) as conn:
            conn.execute("TRUNCATE audit_logs")
    with as_owner(urls) as conn:  # the ALTER was rolled back
        forced = scalar(
            conn, "SELECT relforcerowsecurity FROM pg_class WHERE relname = 'audit_logs'"
        )
        assert forced is True


@pytest.mark.parametrize(
    "metadata",
    [
        '{"password": "x"}',
        '{"Refresh_Token": "x"}',
        '{"request": {"headers": {"Authorization": "Bearer x"}}}',
        '{"items": [{"api_key": "x"}]}',
        '{"client_secret": "x"}',
        '{"cookie": "x"}',
    ],
)
def test_audit_metadata_rejects_credential_like_keys(
    urls: StackUrls, org: Org, metadata: str
) -> None:
    with pytest.raises(errors.CheckViolation, match="metadata_has_no_sensitive_keys"):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            audit_insert(conn, org.id, metadata=metadata)


def test_audit_metadata_allows_ordinary_details(urls: StackUrls, org: Org) -> None:
    with as_app(urls, org.id) as conn:
        audit_insert(
            conn,
            org.id,
            actor_user_id=org.admin_id,
            action="role_changed",
            entity_type="user",
            entity_id=org.customer_user_id,
            metadata='{"from_role": "customer", "to_role": "agent", "note": "token in a value"}',
        )


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"action": "X"}, "action_format"),
        ({"entity_id": uuid.uuid4()}, "entity_id_has_type"),
        ({"metadata": "[]"}, "metadata_is_object"),
    ],
)
def test_audit_checks(
    urls: StackUrls, org: Org, values: dict[str, object], constraint: str
) -> None:
    with pytest.raises(errors.CheckViolation, match=constraint):  # noqa: SIM117
        with as_app(urls, org.id) as conn:
            audit_insert(conn, org.id, **values)


def test_audit_actor_requires_an_organisation(urls: StackUrls, org: Org) -> None:
    with pytest.raises(errors.CheckViolation, match="actor_has_organization"):  # noqa: SIM117
        with as_app(urls, None) as conn:
            audit_insert(conn, None, actor_user_id=org.admin_id)


# --------------------------------------------------------------------- pre-auth resolvers


def test_resolve_organization_by_slug_without_context(urls: StackUrls, org: Org) -> None:
    with as_app(urls, None) as conn:
        assert conn.execute(
            "SELECT * FROM auth_resolve_organization(%s)", (org.slug,)
        ).fetchall() == [(org.id, org.name)]
        assert conn.execute(
            "SELECT * FROM auth_resolve_organization(%s)", (org.slug.upper(),)
        ).fetchall() == [(org.id, org.name)]
        assert (
            conn.execute("SELECT * FROM auth_resolve_organization('no-such-org')").fetchall() == []
        )
        # The resolver does not open the table: direct reads still see nothing.
        assert scalar(conn, "SELECT count(*) FROM organizations") == 0


def test_resolve_session_and_invitation_organisation_by_token_hash(
    urls: StackUrls, org: Org
) -> None:
    with as_app(urls, None) as conn:
        assert (
            scalar(conn, "SELECT auth_resolve_session_organization(%s)", (org.session_hash,))
            == org.id
        )
        assert (
            scalar(conn, "SELECT auth_resolve_invitation_organization(%s)", (org.invitation_hash,))
            == org.id
        )
        assert scalar(conn, "SELECT auth_resolve_session_organization(%s)", (token_hash(),)) is None
        assert (
            scalar(conn, "SELECT auth_resolve_invitation_organization(%s)", (token_hash(),)) is None
        )
        assert scalar(conn, "SELECT count(*) FROM auth_sessions") == 0


def test_revoked_session_still_resolves_for_reuse_detection(urls: StackUrls, org: Org) -> None:
    with as_app(urls, org.id) as conn:
        conn.execute("UPDATE auth_sessions SET revoked_at = now() WHERE id = %s", (org.session_id,))
    with as_app(urls, None) as conn:
        assert (
            scalar(conn, "SELECT auth_resolve_session_organization(%s)", (org.session_hash,))
            == org.id
        )


def test_resolvers_return_only_identifiers(urls: StackUrls, migrated: None) -> None:
    with as_owner(urls) as conn:
        rows = conn.execute(
            "SELECT p.proname, pg_get_function_result(p.oid), p.prosecdef, p.proconfig "
            "FROM pg_proc p WHERE p.proname LIKE 'auth_resolve_%' ORDER BY p.proname"
        ).fetchall()
    assert rows == [
        ("auth_resolve_invitation_organization", "uuid", True, ["search_path=pg_catalog, public"]),
        (
            "auth_resolve_organization",
            "TABLE(id uuid, name text)",
            True,
            ["search_path=pg_catalog, public"],
        ),
        ("auth_resolve_session_organization", "uuid", True, ["search_path=pg_catalog, public"]),
    ]


def test_only_the_app_role_may_execute_resolvers(urls: StackUrls, migrated: None) -> None:
    with as_owner(urls) as conn:
        acls = conn.execute(
            "SELECT proname, proacl::text[] FROM pg_proc WHERE proname LIKE 'auth_resolve_%'"
        ).fetchall()
    for name, acl in acls:
        grantees = {entry.split("=")[0] for entry in acl}
        assert "" not in grantees, f"{name} is executable by PUBLIC"
        assert grantees == {"resolveai_owner", "resolveai_app"}, name
