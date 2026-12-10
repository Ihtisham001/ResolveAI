"""PostgreSQL Row-Level Security for every declared table, as the real app role (no mocks).

Where the app is allowed to do something, each negative probe has a positive control in the
same shape (the same statement in the row's own organisation succeeds), so a rejection is caused
by isolation and not by a broken statement. Where the app is never allowed to do something
(DELETE on soft-delete tables, writes to the role catalogue, moving a row to another
organisation), there is no success case to show: those probes assert the specific SQLSTATE of a
privilege/RLS rejection, in every organisation context. Probes run in rolled-back transactions.

Relation inventory: every table, partitioned table, view, materialized view and foreign table in
every non-system schema must be declared in registry.py. Views must be security_invoker, and
materialized views and foreign tables (which cannot have RLS) must not be readable by the app.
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
from tests.integration.security.registry import (
    GLOBAL_TABLES,
    PROBE_OBJECTS,
    TABLES,
    VIEWS,
    Table,
    TableKind,
    declared_relations,
    harness_model_id,
)
from tests.integration.tickets import (
    SPARE_TICKET,
    TICKET_CUSTOMER,
    create_ticket_rows,
    reference,
    sha256,
    storage_key,
)

APP_ROLE = "resolveai_app"
INSUFFICIENT_PRIVILEGE = "42501"  # both "permission denied" and "violates row-level security"
INVALID_TEXT = "22P02"  # invalid input syntax for type uuid

IDS = [table.name for table in TABLES]


@dataclass(frozen=True)
class Tenant:
    id: uuid.UUID
    rows: dict[str, uuid.UUID]  # table -> key of one row of this organisation
    admin_id: uuid.UUID


def make_tenant(urls: StackUrls, label: str) -> Tenant:
    org = create_org(urls, label)  # one row in every tenant table, written as the app role
    role_id = uuid7()
    with as_owner(urls, org.id) as conn:  # custom roles are maintained by migrations (owner)
        conn.execute(
            "INSERT INTO roles (id, organization_id, key, name) VALUES (%s, %s, %s, 'Custom')",
            (role_id, org.id, f"custom_{secrets.token_hex(3)}"),
        )
    rows = {**row_ids(org), "roles": role_id, **create_ticket_rows(urls, org)}
    return Tenant(org.id, rows, org.admin_id)


@pytest.fixture(scope="module")
def tenants(urls: StackUrls, migrated: None) -> tuple[Tenant, Tenant]:
    return make_tenant(urls, "rls-a"), make_tenant(urls, "rls-b")


@pytest.fixture(scope="module")
def bare_org(urls: StackUrls, migrated: None) -> uuid.UUID:
    """An organisation without a ticket sequence (target of the ticket_sequences INSERT probe,
    whose key is the organisation)."""
    return create_org(urls, "rls-bare").id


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
    return f"SELECT count(*) FROM {table.name} WHERE {table.key_column} = %s"


def insert_for(
    table: Table,
    org: uuid.UUID,
    admin: uuid.UUID,
    conn: psycopg.Connection,
    rows: dict[str, uuid.UUID],
) -> tuple[str, tuple[object, ...]]:
    """A valid INSERT of a new row belonging to ``org`` (``rows``: that organisation's rows)."""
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
        case "ticket_categories":
            return (
                "INSERT INTO ticket_categories (id, organization_id, key, name) "
                "VALUES (%s, %s, %s, 'Probe')",
                (new, org, f"probe_{secrets.token_hex(3)}"),
            )
        case "ticket_sequences":
            return (
                "INSERT INTO ticket_sequences (organization_id, prefix) VALUES (%s, 'PROBE')",
                (org,),
            )
        case "tickets":
            return (
                "INSERT INTO tickets (id, organization_id, reference, customer_id, subject, "
                "description) VALUES (%s, %s, %s, %s, 'Probe', 'Probe description')",
                (new, org, reference(), rows[TICKET_CUSTOMER]),
            )
        case "ticket_messages":
            return (
                "INSERT INTO ticket_messages (id, organization_id, ticket_id, author_user_id, "
                "author_type, visibility, body) VALUES (%s, %s, %s, %s, 'agent', 'internal', "
                "'Probe note')",
                (new, org, rows["tickets"], admin),
            )
        case "attachments":
            return (
                "INSERT INTO attachments (id, organization_id, ticket_id, message_id, "
                "storage_key, original_filename, content_type, size_bytes, sha256) "
                "VALUES (%s, %s, %s, %s, %s, 'probe.txt', 'text/plain', 1, %s)",
                (new, org, rows["tickets"], rows["ticket_messages"], storage_key(), sha256()),
            )
        case "ticket_events":
            return (
                "INSERT INTO ticket_events (id, organization_id, ticket_id, actor_type, "
                "event_type) VALUES (%s, %s, %s, 'system', 'probe_event')",
                (new, org, rows["tickets"]),
            )
        case "customer_feedback":
            return (
                "INSERT INTO customer_feedback (id, organization_id, ticket_id, customer_id, "
                "rating) VALUES (%s, %s, %s, %s, 4)",
                (new, org, rows[SPARE_TICKET], rows[TICKET_CUSTOMER]),
            )
        case "notifications":
            return (
                "INSERT INTO notifications (id, organization_id, user_id, type) "
                "VALUES (%s, %s, %s, 'customer_replied')",
                (new, org, admin),
            )
        case "ticket_ai_analyses":
            return (
                "INSERT INTO ticket_ai_analyses (id, organization_id, ticket_id, reason, status, "
                "error, latency_ms) VALUES (%s, %s, %s, 'manual', 'failed', 'probe', 0)",
                (new, org, rows["tickets"]),
            )
        case "ticket_embeddings":
            return (
                "INSERT INTO ticket_embeddings (ticket_id, organization_id, model_id, embedding) "
                "VALUES (%s, %s, %s, array_fill(0.1::real, ARRAY[384])::vector)",
                (rows[SPARE_TICKET], org, harness_model_id()),
            )
        case "ticket_links":
            return (
                "INSERT INTO ticket_links (id, organization_id, source_ticket_id, "
                "target_ticket_id, link_type, status, origin, decided_by, decided_at) "
                "VALUES (%s, %s, %s, %s, 'related', 'confirmed', 'manual', %s, now())",
                (
                    new,
                    org,
                    rows["tickets"],
                    rows[SPARE_TICKET],
                    admin,
                ),  # the fixture's is duplicate
            )
        case "knowledge_articles":
            return (
                "INSERT INTO knowledge_articles (id, organization_id, title, body_markdown, "
                "author_id, updated_by) VALUES (%s, %s, 'Probe', '', %s, %s)",
                (new, org, admin, admin),
            )
        case "knowledge_chunks":
            return (
                "INSERT INTO knowledge_chunks (id, organization_id, article_id, article_version, "
                "chunk_index, heading_path, content, token_count, embedding, model_id) "
                "VALUES (%s, %s, %s, 1, 1, '', 'Probe', 1, "
                "array_fill(0.1::real, ARRAY[384])::vector, %s)",
                (new, org, rows["knowledge_articles"], harness_model_id()),
            )
        case "ai_response_suggestions":
            return (
                "INSERT INTO ai_response_suggestions (id, organization_id, ticket_id, "
                "requested_by, query_text, outcome, llm_model, prompt_version, latency_ms) "
                "VALUES (%s, %s, %s, %s, 'Probe', 'llm_unavailable', 'none', 'reply-v1', 1)",
                (new, org, rows["tickets"], admin),
            )
        case "agent_profiles":
            return (
                "INSERT INTO agent_profiles (user_id, organization_id) VALUES (%s, %s)",
                (admin, org),
            )
        case "agent_skills":
            return (
                "INSERT INTO agent_skills (user_id, category_id, organization_id) "
                "VALUES (%s, %s, %s)",
                (admin, rows["ticket_categories"], org),
            )
        case "daily_ticket_metrics":
            return (
                "INSERT INTO daily_ticket_metrics (organization_id, metric_date, scope_key) "
                "VALUES (%s, '2026-12-02', 'all')",
                (org,),
            )
        case "business_insights":
            return (
                "INSERT INTO business_insights (id, organization_id, insight_type, metric, "
                "scope_key, current_start, current_end, baseline_start, baseline_end, "
                "current_value, baseline_value, score, evidence, narrative, detector_version) "
                "VALUES (%s, %s, 'volume_spike', 'tickets_created', 'all', '2026-12-02', "
                "'2026-12-08', '2026-11-04', '2026-12-01', 1, 1, 1, '{}'::jsonb, 'P', 'probe')",
                (new, org),
            )
        case "import_jobs":
            return (
                "INSERT INTO import_jobs (id, organization_id, uploaded_by, original_filename, "
                "file_size, file_sha256, encoding, delimiter, headers, preview, total_rows, "
                "status) VALUES (%s, %s, %s, 'p.csv', 1, sha256('p'), 'utf-8', ',', '[]', "
                "'[]', 1, 'cancelled')",
                (new, org, admin),
            )
        case "import_row_errors":
            return (
                "INSERT INTO import_row_errors (id, organization_id, import_job_id, row_number, "
                "kind, errors, raw_row) VALUES (%s, %s, %s, 3, 'duplicate', '[]', '{}')",
                (new, org, rows["import_jobs"]),
            )
        case "sla_policies":
            return (
                "INSERT INTO sla_policies (id, organization_id, name, priority, "
                "first_response_minutes, resolution_minutes, is_active) "
                "VALUES (%s, %s, 'Probe', 'low', 60, 480, false)",
                (new, org),
            )
    raise AssertionError(f"no INSERT probe for {table.name}: add one when declaring the table")


# ------------------------------------------------------------------ relation inventory

SYSTEM_SCHEMAS = (
    "n.nspname NOT IN ('pg_catalog', 'information_schema') "
    "AND n.nspname NOT LIKE 'pg\\_toast%%' AND n.nspname NOT LIKE 'pg\\_temp\\_%%'"
)
RELATION_KINDS = {"r": "table", "p": "partitioned table", "v": "view",
                  "m": "materialized view", "f": "foreign table"}  # fmt: skip


@dataclass(frozen=True)
class Relation:
    kind: str  # pg_class.relkind
    has_organization_column: bool
    security_invoker: bool  # views only
    app_can_select: bool


def relation_inventory(conn: psycopg.Connection) -> dict[str, Relation]:
    """Every relation outside the system schemas, by schema-qualified name (no name filters)."""
    rows = conn.execute(
        "SELECT n.nspname || '.' || c.relname, c.relkind::text, "
        "EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid "
        "        AND a.attname = 'organization_id' AND NOT a.attisdropped), "
        "COALESCE('security_invoker=true' = ANY (c.reloptions) "
        "      OR 'security_invoker=on' = ANY (c.reloptions), false), "
        "has_table_privilege(%s, c.oid, 'SELECT') "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        f"WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND {SYSTEM_SCHEMAS}",
        (APP_ROLE,),
    ).fetchall()
    return {name: Relation(kind, has_org, invoker, select)
            for name, kind, has_org, invoker, select in rows}  # fmt: skip


def inventory_problems(relations: dict[str, Relation]) -> dict[str, str]:
    """Every rule violation, by relation name. Empty means the database is fully declared."""
    problems: dict[str, str] = {}
    present = {name: rel for name, rel in relations.items() if name not in PROBE_OBJECTS}
    for name, rel in present.items():
        kind = RELATION_KINDS[rel.kind]
        if name not in declared_relations():
            problems[name] = f"undeclared {kind}"
        elif name in VIEWS and rel.kind != "v":
            problems[name] = f"declared as a view but is a {kind}"
        elif name not in VIEWS and rel.kind not in ("r", "p"):
            problems[name] = f"{kind} declared as a table"
        elif name in GLOBAL_TABLES and rel.has_organization_column:
            problems[name] = "has organization_id but is declared global"
        if rel.kind == "v" and not rel.security_invoker:
            problems[name] = "view without security_invoker (runs with the owner's rights)"
        if rel.kind in ("m", "f") and rel.app_can_select:
            problems[name] = f"{kind} readable by the app role (it cannot have RLS)"
    for name in sorted(declared_relations() - set(relations)):
        problems[name] = "declared but does not exist"
    return problems


def test_every_relation_in_every_schema_is_declared_and_safe(
    urls: StackUrls, migrated: None
) -> None:
    with as_owner(urls) as conn:
        problems = inventory_problems(relation_inventory(conn))
    assert not problems, (
        f"{problems}. Declare tenant tables in TABLES, global ones in GLOBAL_TABLES (with a "
        "reason) and views in VIEWS (tests/integration/security/registry.py; see its README)."
    )


def test_probe_exclusions_are_exact_names() -> None:
    assert all("." in name and "%" not in name and "*" not in name for name in PROBE_OBJECTS)


def test_hidden_objects_are_discovered(urls: StackUrls, migrated: None) -> None:
    """Regression: objects the first version of the inventory missed are now reported.

    Created by the owner inside a transaction that is always rolled back. (A foreign table
    needs a foreign-data wrapper extension, which the stack does not install; relkind 'f' is
    covered by the same query and rules.)
    """
    schema = f"p2t6_hidden_{secrets.token_hex(4)}"
    names = {
        "underscore": "public._p2t6_shadow_tickets",
        "other_schema": f"{schema}.tickets",
        "view": "public.p2t6_session_orgs",
        "matview": "public.p2t6_user_counts",
    }
    with psycopg.connect(libpq_dsn(urls.owner_db)) as conn:
        try:
            conn.execute(f"CREATE TABLE {names['underscore']} (id uuid, organization_id uuid)")
            conn.execute(f"CREATE SCHEMA {schema}")
            conn.execute(f"CREATE TABLE {names['other_schema']} (id uuid, organization_id uuid)")
            conn.execute(
                f"CREATE VIEW {names['view']} AS SELECT organization_id FROM auth_sessions"
            )
            conn.execute(
                f"CREATE MATERIALIZED VIEW {names['matview']} AS "
                "SELECT organization_id, count(*) FROM users GROUP BY 1 WITH NO DATA"
            )
            problems = inventory_problems(relation_inventory(conn))
        finally:
            conn.rollback()
    assert set(names.values()) <= set(problems), problems
    assert "security_invoker" in problems[names["view"]]
    assert "readable by the app role" in problems[names["matview"]]
    assert problems[names["underscore"]] == "undeclared table"
    assert problems[names["other_schema"]] == "undeclared table"


def test_a_view_without_security_invoker_leaks_across_organisations(
    urls: StackUrls, tenants: "tuple[Tenant, Tenant]"
) -> None:
    """Regression: reproduces the leak the view rule exists for, with a positive control.

    An ordinary view over auth_sessions runs with the owner's rights; the owner has the
    pre-auth resolver's cross-organisation SELECT policy, so the app role (bound to B) reads A's
    rows through it. The same view with security_invoker = true shows only B. Both views are
    dropped in ``finally``.
    """
    a, b = tenants
    suffix = secrets.token_hex(4)
    leaky, safe = f"public.p2t6_leaky_{suffix}", f"public.p2t6_safe_{suffix}"
    select = "SELECT organization_id FROM auth_sessions"
    try:
        with psycopg.connect(libpq_dsn(urls.owner_db), autocommit=True) as conn:
            conn.execute(f"CREATE VIEW {leaky} AS {select}")
            conn.execute(f"CREATE VIEW {safe} WITH (security_invoker = true) AS {select}")
            problems = inventory_problems(relation_inventory(conn))
        with app_txn(urls, str(b.id)) as conn:
            direct = {r[0] for r in conn.execute("SELECT organization_id FROM auth_sessions")}
            via_leaky = {r[0] for r in conn.execute(f"SELECT organization_id FROM {leaky}")}
            via_safe = {r[0] for r in conn.execute(f"SELECT organization_id FROM {safe}")}
    finally:
        with psycopg.connect(libpq_dsn(urls.owner_db), autocommit=True) as conn:
            conn.execute(f"DROP VIEW IF EXISTS {leaky}")
            conn.execute(f"DROP VIEW IF EXISTS {safe}")
    assert direct == {b.id}  # positive control: RLS on the table itself
    assert a.id in via_leaky  # the leak, reproduced
    assert via_safe == {b.id}  # security_invoker keeps RLS
    assert "security_invoker" in problems[leaky]
    assert problems[safe] == "undeclared view"  # safe, but still has to be declared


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
        visible = {row[0] for row in conn.execute(f"SELECT {table.key_column} FROM {table.name}")}
    assert a.rows[table.name] not in visible
    assert b.rows[table.name] in visible  # positive control


# ----------------------------------------------------------------------------- writing


@pytest.mark.parametrize("table", TABLES, ids=IDS)
def test_cannot_insert_rows_for_another_organisation(
    table: Table, urls: StackUrls, tenants: tuple[Tenant, Tenant], bare_org: uuid.UUID
) -> None:
    a, b = tenants
    target = {"organizations": uuid7(), "ticket_sequences": bare_org}.get(table.name, a.id)
    with as_owner(urls) as conn:
        sql, params = insert_for(table, target, a.admin_id, conn, a.rows)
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
    sql = f"UPDATE {table.name} SET {table.update_set} WHERE {table.key_column} = %s"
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
    sql = f"DELETE FROM {table.name} WHERE {table.key_column} = %s"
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
    sql = f"UPDATE {table.name} SET {table.org_column} = %s WHERE {table.key_column} = %s"
    assert outcome(urls, str(a.id), sql, (b.id, a.rows[table.name])) == INSUFFICIENT_PRIVILEGE
