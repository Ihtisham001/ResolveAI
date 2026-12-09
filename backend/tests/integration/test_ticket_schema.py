"""P3-T2 ticket schema: policies, privileges, triggers, constraints, cross-organisation keys,
search columns, the default-data backfill and the migration cycle.

Tenant isolation of every ticket table (reads, writes, moves, per organisation context) is
covered generically by the security harness (security/test_rls_tables.py, registry.py).
"""

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from alembic import command

from app.core.ids import uuid7
from app.modules.tickets.defaults import (
    DEFAULT_CATEGORIES,
    format_reference,
    reference_prefix,
)
from tests.integration.conftest import StackUrls, alembic_config, libpq_dsn
from tests.integration.identity import Org, as_app, as_owner, create_org, scalar
from tests.integration.tickets import (
    SPARE_TICKET,
    TICKET_CUSTOMER,
    create_ticket_rows,
    reference,
    sha256,
    storage_key,
)

pytestmark = pytest.mark.integration

TICKET_TABLES = (
    "ticket_categories",
    "ticket_sequences",
    "tickets",
    "ticket_messages",
    "attachments",
    "ticket_events",
    "customer_feedback",
    "notifications",
    "ticket_embeddings",
)
TICKET_FUNCTIONS = {"bump_ticket_version", "reject_ticket_event_change"}


@pytest.fixture(scope="module")
def world(urls: StackUrls, migrated: None) -> tuple[Org, dict[str, uuid.UUID], Org]:
    a = create_org(urls, "tkt-a")
    rows = create_ticket_rows(urls, a)
    b = create_org(urls, "tkt-b")
    create_ticket_rows(urls, b)
    return a, rows, b


@pytest.fixture
def owner(urls: StackUrls, migrated: None) -> Iterator[psycopg.Connection]:
    with as_owner(urls) as conn:
        yield conn


def sqlstate_of(
    urls: StackUrls, org: uuid.UUID, sql: str, params: tuple[object, ...] | dict[str, object]
) -> str:
    """Run one statement as the app role inside ``org`` (rolled back); its SQLSTATE or 'ok'."""
    with psycopg.connect(libpq_dsn(urls.app_db)) as conn:
        try:
            conn.execute("SELECT set_config('app.org_id', %s, true)", (str(org),))
            conn.execute(sql, params)
            return "ok"
        except psycopg.Error as error:
            return str(error.sqlstate)
        finally:
            conn.rollback()


# --------------------------------------------------------------------- policies & privileges


def test_every_ticket_table_has_exactly_the_tenant_isolation_policy(
    owner: psycopg.Connection,
) -> None:
    rows = owner.execute(
        "SELECT tablename, policyname, cmd, roles::text[], qual = with_check, "
        "position('current_setting(''app.org_id''::text, true)' IN qual) > 0 "
        "FROM pg_policies WHERE tablename = ANY(%s)",
        (list(TICKET_TABLES),),
    ).fetchall()
    # Plus the owner-only lookup behind the analysis sweeper's SECURITY DEFINER function
    # (migration 0008); the app role never gets it.
    assert sorted(rows) == sorted(
        [(table, "tenant_isolation", "ALL", ["public"], True, True) for table in TICKET_TABLES]
        + [("tickets", "owner_sweeper_lookup", "SELECT", ["resolveai_owner"], None, False)]
        # The SLA sweep's lookup reads ticket events (migration 0014).
        + [("ticket_events", "owner_sweeper_lookup", "SELECT", ["resolveai_owner"], None, False)]
        + [
            (
                "ticket_embeddings",
                "owner_sweeper_lookup",
                "SELECT",
                ["resolveai_owner"],
                None,
                False,
            )
        ]
    )
    flags = owner.execute(
        "SELECT relname, relrowsecurity AND relforcerowsecurity FROM pg_class "
        "WHERE oid = ANY(%s::regclass[])",
        ([f"public.{t}" for t in TICKET_TABLES],),
    ).fetchall()
    assert dict(flags) == dict.fromkeys(TICKET_TABLES, True)


PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
EXPECTED_APP_PRIVILEGES = {  # D-P3T2-5
    "ticket_categories": {"SELECT", "INSERT", "UPDATE"},
    "ticket_sequences": {"SELECT", "INSERT", "UPDATE"},
    "tickets": {"SELECT", "INSERT", "UPDATE"},
    "ticket_messages": {"SELECT", "INSERT"},
    "attachments": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "ticket_events": {"SELECT", "INSERT"},
    "customer_feedback": {"SELECT", "INSERT", "UPDATE"},
    "notifications": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "ticket_embeddings": {"SELECT", "INSERT", "UPDATE"},  # P6-T1: replaced, never deleted
}


def test_app_role_privileges_are_least_privilege(owner: psycopg.Connection) -> None:
    actual = {
        table: {
            privilege
            for privilege in PRIVILEGES
            if scalar(
                owner, "SELECT has_table_privilege('resolveai_app', %s, %s)", (table, privilege)
            )
        }
        for table in TICKET_TABLES
    }
    assert actual == EXPECTED_APP_PRIVILEGES


def test_ticket_objects_are_owned_by_the_owner_role(owner: psycopg.Connection) -> None:
    owners = owner.execute(
        "SELECT DISTINCT tableowner FROM pg_tables WHERE tablename = ANY(%s)",
        (list(TICKET_TABLES),),
    ).fetchall()
    assert owners == [("resolveai_owner",)]


# ---------------------------------------------------------------------------------- triggers


def test_ticket_version_and_updated_at_rise_on_every_update(
    urls: StackUrls, world: tuple[Org, dict[str, uuid.UUID], Org]
) -> None:
    a, rows, _ = world
    ticket = rows["tickets"]
    with as_app(urls, a.id) as conn:
        before = conn.execute(
            "SELECT version, updated_at FROM tickets WHERE id = %s", (ticket,)
        ).fetchone()
        # A client cannot pick the version: the trigger overrides it.
        conn.execute(
            "UPDATE tickets SET priority = 'high', version = 1000 WHERE id = %s", (ticket,)
        )
        conn.execute("UPDATE tickets SET priority = 'low' WHERE id = %s", (ticket,))
        after = conn.execute(
            "SELECT version, updated_at FROM tickets WHERE id = %s", (ticket,)
        ).fetchone()
        conn.rollback()
    assert before is not None and after is not None
    assert after[0] == before[0] + 2
    assert after[1] >= before[1]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE ticket_events SET event_type = 'tampered' WHERE id = %s",
        "DELETE FROM ticket_events WHERE id = %s",
    ],
    ids=["update", "delete"],
)
def test_ticket_events_are_append_only_even_for_the_owner(
    sql: str, urls: StackUrls, world: tuple[Org, dict[str, uuid.UUID], Org]
) -> None:
    a, rows, _ = world
    with as_owner(urls, a.id) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="append-only"):
            conn.execute(sql, (rows["ticket_events"],))
        conn.rollback()
    # And the app role has no privilege at all.
    assert sqlstate_of(urls, a.id, sql, (rows["ticket_events"],)) == "42501"


def test_ticket_events_cannot_be_truncated_even_by_the_owner(
    urls: StackUrls, migrated: None
) -> None:
    with as_owner(urls) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="append-only"):
            conn.execute("TRUNCATE ticket_events")
        conn.rollback()


def test_messages_are_immutable_for_the_app(
    urls: StackUrls, world: tuple[Org, dict[str, uuid.UUID], Org]
) -> None:
    a, rows, _ = world
    message = rows["ticket_messages"]
    assert (
        sqlstate_of(urls, a.id, "SELECT 1 FROM ticket_messages WHERE id = %s", (message,)) == "ok"
    )
    for sql in (
        "UPDATE ticket_messages SET visibility = 'internal' WHERE id = %s",
        "DELETE FROM ticket_messages WHERE id = %s",
    ):
        assert sqlstate_of(urls, a.id, sql, (message,)) == "42501"


# ------------------------------------------------------------------------------- constraints

CHECK = "23514"
UNIQUE = "23505"
NOT_NULL = "23502"
FOREIGN_KEY = "23503"

TICKET_INSERT = (
    "INSERT INTO tickets (id, organization_id, reference, customer_id, subject, description, "
    "status, priority, category_id, category_source, resolved_at, closed_at, escalated) "
    "VALUES (%(id)s, %(org)s, %(reference)s, %(customer)s, %(subject)s, %(description)s, "
    "%(status)s, %(priority)s, %(category)s, %(category_source)s, %(resolved_at)s, "
    "%(closed_at)s, %(escalated)s)"
)


def ticket_values(a: Org, rows: dict[str, uuid.UUID], **overrides: object) -> dict[str, object]:
    return {
        "id": uuid7(),
        "org": a.id,
        "reference": reference(),
        "customer": rows[TICKET_CUSTOMER],
        "subject": "Printer on fire",
        "description": "It started smoking after the update.",
        "status": "open",
        "priority": "medium",
        "category": None,
        "category_source": None,
        "resolved_at": None,
        "closed_at": None,
        "escalated": False,
        **overrides,
    }


def test_valid_ticket_insert_succeeds(
    urls: StackUrls, world: tuple[Org, dict[str, uuid.UUID], Org]
) -> None:
    """Positive control for the constraint cases below."""
    a, rows, _ = world
    with psycopg.connect(libpq_dsn(urls.app_db)) as conn:
        conn.execute("SELECT set_config('app.org_id', %s, true)", (str(a.id),))
        conn.execute(TICKET_INSERT, ticket_values(a, rows))
        conn.rollback()


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"reference": "acme-000001"}, CHECK),
        ({"reference": "ACME-12"}, CHECK),
        ({"reference": "TOOLONGPREFIX-000001"}, CHECK),
        ({"subject": "   "}, CHECK),
        ({"subject": "x" * 201}, CHECK),
        ({"description": ""}, CHECK),
        ({"description": "x" * 10_001}, CHECK),
        ({"status": "deleted"}, CHECK),
        ({"priority": "urgent"}, CHECK),
        ({"category_source": "agent"}, CHECK),  # a source without a category
        ({"status": "resolved"}, CHECK),  # without resolved_at
        ({"status": "closed", "resolved_at": "2026-12-01"}, CHECK),  # without closed_at
        ({"status": "escalated"}, CHECK),  # without the escalated flag
    ],
    ids=[
        "reference-lowercase",
        "reference-short-number",
        "reference-long-prefix",
        "subject-blank",
        "subject-too-long",
        "description-empty",
        "description-too-long",
        "status-unknown",
        "priority-unknown",
        "category-source-without-category",
        "resolved-without-time",
        "closed-without-time",
        "escalated-without-flag",
    ],
)
def test_ticket_checks_reject_invalid_rows(
    overrides: dict[str, object],
    expected: str,
    urls: StackUrls,
    world: tuple[Org, dict[str, uuid.UUID], Org],
) -> None:
    a, rows, _ = world
    assert sqlstate_of(urls, a.id, TICKET_INSERT, ticket_values(a, rows, **overrides)) == expected


def test_category_needs_its_source(
    urls: StackUrls, world: tuple[Org, dict[str, uuid.UUID], Org]
) -> None:
    a, rows, _ = world
    category = rows["ticket_categories"]
    values = ticket_values(a, rows, category=category)
    assert sqlstate_of(urls, a.id, TICKET_INSERT, values) == CHECK
    values = ticket_values(a, rows, category=category, category_source="ai")
    assert sqlstate_of(urls, a.id, TICKET_INSERT, values) == "ok"


def test_references_are_unique_per_organisation_only(
    urls: StackUrls, world: tuple[Org, dict[str, uuid.UUID], Org]
) -> None:
    a, rows, b = world
    taken = scalar_in(urls, a.id, "SELECT reference FROM tickets WHERE id = %s", rows["tickets"])
    assert sqlstate_of(urls, a.id, TICKET_INSERT, ticket_values(a, rows, reference=taken)) == UNIQUE
    b_rows = {TICKET_CUSTOMER: first_customer(urls, b)}
    assert sqlstate_of(urls, b.id, TICKET_INSERT, ticket_values(b, b_rows, reference=taken)) == "ok"


def scalar_in(urls: StackUrls, org: uuid.UUID, sql: str, *params: object) -> object:
    with as_app(urls, org) as conn:
        return scalar(conn, sql, params)


def first_customer(urls: StackUrls, org: Org) -> uuid.UUID:
    value = scalar_in(
        urls, org.id, "SELECT id FROM customers WHERE user_id IS NULL ORDER BY id LIMIT 1"
    )
    assert isinstance(value, uuid.UUID)
    return value


def bad_rows(a: Org, rows: dict[str, uuid.UUID]) -> list[tuple[str, str, tuple[object, ...]]]:
    """(id, statement, params) that a check or unique constraint must reject."""
    ticket, message = rows["tickets"], rows["ticket_messages"]
    attachment = (
        "INSERT INTO attachments (id, organization_id, ticket_id, message_id, storage_key, "
        "original_filename, content_type, size_bytes, sha256) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
    )
    return [
        ("customer-internal-note",
         "INSERT INTO ticket_messages (id, organization_id, ticket_id, author_user_id, "
         "author_type, visibility, body) VALUES (%s, %s, %s, %s, 'customer', 'internal', 'x')",
         (uuid7(), a.id, ticket, a.customer_user_id)),
        ("message-author-type",
         "INSERT INTO ticket_messages (id, organization_id, ticket_id, author_type, body) "
         "VALUES (%s, %s, %s, 'robot', 'x')", (uuid7(), a.id, ticket)),
        ("message-empty-body",
         "INSERT INTO ticket_messages (id, organization_id, ticket_id, author_type, body) "
         "VALUES (%s, %s, %s, 'system', ' ')", (uuid7(), a.id, ticket)),
        ("attachment-type", attachment,
         (uuid7(), a.id, ticket, message, storage_key(), "x.exe", "application/x-msdownload", 10,
          sha256())),
        ("attachment-too-large", attachment,
         (uuid7(), a.id, ticket, message, storage_key(), "x.pdf", "application/pdf",
          5 * 1024 * 1024 + 1, sha256())),
        ("attachment-empty", attachment,
         (uuid7(), a.id, ticket, message, storage_key(), "x.txt", "text/plain", 0, sha256())),
        ("attachment-sha256", attachment,
         (uuid7(), a.id, ticket, message, storage_key(), "x.txt", "text/plain", 1, b"short")),
        ("attachment-storage-key", attachment,
         (uuid7(), a.id, ticket, message, "../../etc/passwd", "x.txt", "text/plain", 1, sha256())),
        # Migration 0006 (P3-T5): every attachment belongs to a message.
        ("attachment-without-message",
         "INSERT INTO attachments (id, organization_id, ticket_id, storage_key, "
         "original_filename, content_type, size_bytes, sha256) "
         "VALUES (%s, %s, %s, %s, 'x.txt', 'text/plain', 1, %s)",
         (uuid7(), a.id, ticket, storage_key(), sha256())),
        ("event-user-without-id",
         "INSERT INTO ticket_events (id, organization_id, ticket_id, actor_type, event_type) "
         "VALUES (%s, %s, %s, 'user', 'created')", (uuid7(), a.id, ticket)),
        ("event-value-not-object",
         "INSERT INTO ticket_events (id, organization_id, ticket_id, actor_type, event_type, "
         "to_value) VALUES (%s, %s, %s, 'system', 'created', '\"open\"')",
         (uuid7(), a.id, ticket)),
        ("event-type-format",
         "INSERT INTO ticket_events (id, organization_id, ticket_id, actor_type, event_type) "
         "VALUES (%s, %s, %s, 'system', 'Drop Table')", (uuid7(), a.id, ticket)),
        ("feedback-rating-low",
         "INSERT INTO customer_feedback (id, organization_id, ticket_id, customer_id, rating) "
         "VALUES (%s, %s, %s, %s, 0)", (uuid7(), a.id, rows[SPARE_TICKET], rows[TICKET_CUSTOMER])),
        ("feedback-rating-high",
         "INSERT INTO customer_feedback (id, organization_id, ticket_id, customer_id, rating) "
         "VALUES (%s, %s, %s, %s, 6)", (uuid7(), a.id, rows[SPARE_TICKET], rows[TICKET_CUSTOMER])),
        ("feedback-second-rating",
         "INSERT INTO customer_feedback (id, organization_id, ticket_id, customer_id, rating) "
         "VALUES (%s, %s, %s, %s, 3)", (uuid7(), a.id, ticket, rows[TICKET_CUSTOMER])),
        ("notification-type",
         "INSERT INTO notifications (id, organization_id, user_id, type) "
         "VALUES (%s, %s, %s, 'spam')", (uuid7(), a.id, a.admin_id)),
        ("notification-payload",
         "INSERT INTO notifications (id, organization_id, user_id, type, payload) "
         "VALUES (%s, %s, %s, 'ticket_assigned', '[]')", (uuid7(), a.id, a.admin_id)),
        ("category-key",
         "INSERT INTO ticket_categories (id, organization_id, key, name) "
         "VALUES (%s, %s, 'Bad Key', 'X')", (uuid7(), a.id)),
        ("category-duplicate-key",
         "INSERT INTO ticket_categories (id, organization_id, key, name) "
         "VALUES (%s, %s, 'payment_issues', 'X')", (uuid7(), a.id)),
        ("sequence-prefix",
         "UPDATE ticket_sequences SET prefix = 'acme' WHERE organization_id = %s", (a.id,)),
        ("sequence-zero",
         "UPDATE ticket_sequences SET next_value = 0 WHERE organization_id = %s", (a.id,)),
    ]  # fmt: skip


BAD_ROW_IDS = [
    "customer-internal-note", "message-author-type", "message-empty-body", "attachment-type",
    "attachment-too-large", "attachment-empty", "attachment-sha256", "attachment-storage-key",
    "attachment-without-message",
    "event-user-without-id", "event-value-not-object", "event-type-format", "feedback-rating-low",
    "feedback-rating-high", "feedback-second-rating", "notification-type", "notification-payload",
    "category-key", "category-duplicate-key", "sequence-prefix", "sequence-zero",
]  # fmt: skip


@pytest.mark.parametrize("case", BAD_ROW_IDS)
def test_checks_reject_invalid_rows_in_every_ticket_table(
    case: str, urls: StackUrls, world: tuple[Org, dict[str, uuid.UUID], Org]
) -> None:
    a, rows, _ = world
    cases = {name: (sql, params) for name, sql, params in bad_rows(a, rows)}
    assert set(cases) == set(BAD_ROW_IDS)
    sql, params = cases[case]
    assert sqlstate_of(urls, a.id, sql, params) in (CHECK, UNIQUE, NOT_NULL)


# ------------------------------------------------------------- cross-organisation references


def cross_org_rows(
    a: Org, rows: dict[str, uuid.UUID], b: Org, b_rows: dict[str, uuid.UUID]
) -> dict[str, tuple[str, tuple[object, ...] | dict[str, object]]]:
    """Rows of organisation A that point at one of B's rows (each must be refused)."""
    ticket = rows["tickets"]
    return {
        "ticket-customer": (
            TICKET_INSERT,
            ticket_values(a, rows, customer=b_rows[TICKET_CUSTOMER]),
        ),
        "ticket-category": (
            "UPDATE tickets SET category_id = %s, category_source = 'agent' WHERE id = %s",
            (b_rows["ticket_categories"], ticket),
        ),
        "ticket-assignee": (
            "UPDATE tickets SET assignee_id = %s WHERE id = %s",
            (b.admin_id, ticket),
        ),
        "message-ticket": (
            "INSERT INTO ticket_messages (id, organization_id, ticket_id, author_type, body) "
            "VALUES (%s, %s, %s, 'system', 'x')",
            (uuid7(), a.id, b_rows["tickets"]),
        ),
        "message-author": (
            "INSERT INTO ticket_messages (id, organization_id, ticket_id, author_user_id, "
            "author_type, body) VALUES (%s, %s, %s, %s, 'agent', 'x')",
            (uuid7(), a.id, ticket, b.admin_id),
        ),
        "attachment-message": (
            "UPDATE attachments SET message_id = %s WHERE id = %s",
            (b_rows["ticket_messages"], rows["attachments"]),
        ),
        "event-actor": (
            "INSERT INTO ticket_events (id, organization_id, ticket_id, actor_user_id, actor_type, "
            "event_type) VALUES (%s, %s, %s, %s, 'user', 'created')",
            (uuid7(), a.id, ticket, b.admin_id),
        ),
        "feedback-customer": (
            "INSERT INTO customer_feedback (id, organization_id, ticket_id, customer_id, rating) "
            "VALUES (%s, %s, %s, %s, 4)",
            (uuid7(), a.id, rows[SPARE_TICKET], b_rows[TICKET_CUSTOMER]),
        ),
        "notification-user": (
            "INSERT INTO notifications (id, organization_id, user_id, type) "
            "VALUES (%s, %s, %s, 'ticket_assigned')",
            (uuid7(), a.id, b.admin_id),
        ),
    }


CROSS_ORG_IDS = [
    "ticket-customer", "ticket-category", "ticket-assignee", "message-ticket", "message-author",
    "attachment-message", "event-actor", "feedback-customer", "notification-user",
]  # fmt: skip


@pytest.fixture(scope="module")
def two_worlds(
    urls: StackUrls, migrated: None
) -> tuple[Org, dict[str, uuid.UUID], Org, dict[str, uuid.UUID]]:
    a, b = create_org(urls, "fk-a"), create_org(urls, "fk-b")
    return a, create_ticket_rows(urls, a), b, create_ticket_rows(urls, b)


@pytest.mark.parametrize("case", CROSS_ORG_IDS)
def test_references_to_another_organisations_rows_are_refused(
    case: str,
    urls: StackUrls,
    two_worlds: tuple[Org, dict[str, uuid.UUID], Org, dict[str, uuid.UUID]],
) -> None:
    a, rows, b, b_rows = two_worlds
    cases = cross_org_rows(a, rows, b, b_rows)
    assert set(cases) == set(CROSS_ORG_IDS)
    sql, params = cases[case]
    # Positive control: the same statement pointing at A's own row is accepted.
    own = cross_org_rows(a, rows, a, rows)[case]
    assert sqlstate_of(urls, a.id, *own) == "ok", case
    assert sqlstate_of(urls, a.id, sql, params) == FOREIGN_KEY


# ----------------------------------------------------------------------------- search columns


def test_search_vector_is_generated_and_matches_stemmed_words(
    urls: StackUrls, world: tuple[Org, dict[str, uuid.UUID], Org]
) -> None:
    a, rows, _ = world
    with as_app(urls, a.id) as conn:
        found = scalar(
            conn,
            "SELECT count(*) FROM tickets WHERE id = %s "
            "AND search_vector @@ plainto_tsquery('english', 'exporting invoice')",
            (rows["tickets"],),
        )
        indexes = {
            row[0]
            for row in conn.execute("SELECT indexname FROM pg_indexes WHERE tablename = 'tickets'")
        }
    assert found == 1
    assert {"ix_tickets_search_vector", "ix_tickets_subject_trgm"} <= indexes


# ------------------------------------------------------------- defaults, backfill, migration


@pytest.mark.parametrize(
    ("slug", "prefix"),
    [
        ("acme", "ACME"),
        ("acme-support", "ACMESUPPOR"),
        ("e2e-portal-1a2b", "E2EPORTAL1"),
        ("abc", "ABC"),
        ("---", "TKT"),
    ],
)
def test_reference_prefix(slug: str, prefix: str) -> None:
    assert reference_prefix(slug) == prefix
    assert format_reference(prefix, 123).startswith(f"{prefix}-000123")


def test_reference_numbers_grow_past_six_digits() -> None:
    assert format_reference("ACME", 1) == "ACME-000001"
    assert format_reference("ACME", 1_234_567) == "ACME-1234567"


def ticket_objects(urls: StackUrls) -> tuple[set[str], set[str]]:
    with psycopg.connect(libpq_dsn(urls.owner_db)) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                "AND tablename = ANY(%s)",
                (list(TICKET_TABLES),),
            )
        }
        functions = {
            row[0]
            for row in conn.execute(
                "SELECT proname FROM pg_proc WHERE proname = ANY(%s)", (sorted(TICKET_FUNCTIONS),)
            )
        }
    return tables, functions


def test_upgrade_backfills_defaults_for_existing_organisations_and_downgrade_removes_all(
    urls: StackUrls, migrated: None
) -> None:
    config = alembic_config(urls.owner_db)
    try:
        command.downgrade(config, "0002")
        assert ticket_objects(urls) == (set(), set())
        older = create_org(urls, "pre-0003")  # exists before the ticket tables do
        command.upgrade(config, "head")
        assert ticket_objects(urls) == (set(TICKET_TABLES), TICKET_FUNCTIONS)
        with as_app(urls, older.id) as conn:
            categories = conn.execute(
                "SELECT key, name, ml_label, is_active, id FROM ticket_categories ORDER BY key"
            ).fetchall()
            sequence = conn.execute("SELECT prefix, next_value FROM ticket_sequences").fetchall()
    finally:
        command.upgrade(config, "head")
    assert sorted((k, n, m, active) for k, n, m, active, _ in categories) == sorted(
        (key, name, key, True) for key, name in DEFAULT_CATEGORIES
    )
    assert {row[4].version for row in categories} == {7}  # UUIDv7 like every other id
    assert sequence == [(reference_prefix(older.slug), 1)]
