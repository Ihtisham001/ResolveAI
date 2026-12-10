"""The security registry: every HTTP route and every tenant-owned table, declared once.

CI fails (D3, strict) when the application has a route or a tenant table that is not declared
here, when a declaration no longer exists, or when a route's real dependencies disagree with its
declared access level. Declaring a route is what enrols it in the permission matrix and the
cross-organisation tests, so a new module cannot skip them.

How to register a new module: see README.md in this directory.
"""

import inspect
import json
import os
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import psycopg
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.routing import BaseRoute

from app.modules.auth.dependencies import current_context
from app.modules.auth.tokens import AccessTokenService
from tests.integration.conftest import libpq_dsn
from tests.integration.security.world import API, Org, add_staff, create_ticket, invite

# ------------------------------------------------------------------------------ route model


class Access(Enum):
    PUBLIC = "public"  # no token needed (signup, login, health, ...)
    AUTHENTICATED = "authenticated"  # any valid token, no permission (e.g. /auth/me)
    PROTECTED = "protected"  # valid token AND every listed permission


@dataclass(frozen=True)
class Ctx:
    """What a scenario needs to build a request inside one organisation."""

    client: TestClient
    tokens: AccessTokenService
    org: Org


@dataclass(frozen=True)
class Call:
    method: str
    path: str
    json: dict[str, Any] | None = None
    # Request headers besides Authorization (e.g. If-Match on ticket changes, P3-T3).
    headers: dict[str, str] = field(default_factory=dict)
    # A raw body instead of JSON (P11: imports upload the CSV itself as text/csv).
    content: bytes | None = None

    def with_auth(self, auth: dict[str, str]) -> dict[str, str]:
        """This call's headers plus the caller's (``auth`` wins on a clash)."""
        return {**self.headers, **auth}


@dataclass(frozen=True)
class Resource:
    """A route that addresses one resource by id (``{...}`` in its path).

    ``create`` makes a fresh resource in ``ctx.org`` and returns its id. ``call`` builds the
    request for an id. ``snapshot`` returns the resource as its own organisation sees it (or None
    if gone), used to prove a cross-organisation attempt changed nothing.
    """

    create: Callable[[Ctx], uuid.UUID]
    call: Callable[[uuid.UUID], Call]
    snapshot: Callable[[Ctx, uuid.UUID], dict[str, Any] | None]


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    access: Access
    permissions: frozenset[str] = frozenset()
    success: int = 200
    # Builds a valid request in ctx.org (None for public routes, which have their own tests).
    prepare: Callable[[Ctx], Call] | None = None
    resource: Resource | None = None
    # Readable (GET) routes must say what tenant data a caller sees, so the cross-organisation
    # leak check has a positive control: ids of the caller's own organisation that MUST appear
    # in the response. A route that returns no tenant data says so with no_tenant_data=True.
    own_ids: Callable[[Org, str], set[uuid.UUID]] | None = None
    no_tenant_data: bool = False
    # Accepts the shared ``cursor`` pagination parameter (keyset: the items after the cursor).
    paginated: bool = False
    # The role whose own call is the positive control in the cross-organisation tests (and who
    # pages through lists). Customer routes are called by customers.
    actor: str = "admin"
    # The response is a file, not JSON (attachment downloads, P3-T5): leak checks read its text.
    # Such a route declares ``own_ids`` (what the file itself must contain), because a file does
    # not carry its own id.
    binary: bool = False

    @property
    def key(self) -> tuple[str, str]:
        return (self.method, self.path)

    def build(self, ctx: Ctx) -> Call:
        if self.resource is not None:
            return self.resource.call(self.resource.create(ctx))
        assert self.prepare is not None, f"{self.key} has no request builder"
        return self.prepare(ctx)


# ----------------------------------------------------------------------- scenario helpers


def listed_item(ctx: Ctx, list_path: str, item_id: uuid.UUID) -> dict[str, Any] | None:
    """The item with ``item_id`` from a paginated list endpoint, read by the org admin."""
    cursor: str | None = None
    while True:
        params = {"limit": "100", **({"cursor": cursor} if cursor else {})}
        response = ctx.client.get(f"{API}{list_path}", params=params, headers=ctx.org.admin.headers)
        assert response.status_code == 200, response.text
        body = response.json()
        for item in body["items"]:
            if item["id"] == str(item_id):
                return dict(item)
        cursor = body["next_cursor"]
        if cursor is None:
            return None


def new_staff_id(ctx: Ctx) -> uuid.UUID:
    return add_staff(ctx.client, ctx.tokens, ctx.org, "agent").user_id


def new_invitation_id(ctx: Ctx) -> uuid.UUID:
    invitation_id, _, _ = invite(ctx.client, ctx.org)
    return invitation_id


def fresh_email() -> str:
    return f"invitee-{uuid.uuid4().hex[:10]}@example.test"


USERS_MANAGE = frozenset({"users.manage"})


# P3-T3 tickets ---------------------------------------------------------------------------


def new_ticket(ctx: Ctx) -> uuid.UUID:
    """A fresh open ticket of ctx.org's customer, at version 1."""
    return create_ticket(ctx.client, ctx.org)


def staff_call(ctx: Ctx, method: str, path: str, json: dict[str, Any], version: int) -> None:
    response = ctx.client.request(
        method,
        f"{API}{path}",
        json=json,
        headers={**ctx.org.admin.headers, "If-Match": f'"{version}"'},
    )
    assert response.status_code == 200, response.text


def resolved_ticket(ctx: Ctx) -> uuid.UUID:
    ticket_id = new_ticket(ctx)
    staff_call(ctx, "POST", f"/tickets/{ticket_id}/status", {"status": "in_progress"}, 1)
    staff_call(ctx, "POST", f"/tickets/{ticket_id}/status", {"status": "resolved"}, 2)
    return ticket_id


def ticket_with_reply(ctx: Ctx) -> uuid.UUID:
    """A ticket with two messages: the description and a customer reply."""
    ticket_id = new_ticket(ctx)
    response = ctx.client.post(
        f"{API}/portal/tickets/{ticket_id}/messages",
        json={"body": "Any news on this?"},
        headers=ctx.org.customer.headers,
    )
    assert response.status_code == 201, response.text
    ctx.org.known_ids.add(uuid.UUID(response.json()["id"]))
    return ticket_id


def ticket_with_history(ctx: Ctx) -> uuid.UUID:
    """A ticket with two events: created and priority_changed."""
    ticket_id = new_ticket(ctx)
    staff_call(ctx, "PATCH", f"/tickets/{ticket_id}", {"priority": "high"}, 1)
    return ticket_id


# P5-T8: a stored analysis needs a model row. The harness keeps one inactive, global row of its
# own (never in the lock, never loaded); other tests leave rows named HARNESS_MODEL alone.
HARNESS_MODEL = "harness-probe"
_ANALYSIS_OF: dict[uuid.UUID, uuid.UUID] = {}  # ticket id -> its analysis (apply route)


def harness_model_id() -> uuid.UUID:
    with psycopg.connect(libpq_dsn(os.environ["RESOLVEAI_TEST_MIGRATION_DATABASE_URL"])) as conn:
        conn.execute(
            "INSERT INTO ml_models (id, task, name, version, artifact_uri, sha256, dataset_ref) "
            "VALUES (gen_random_uuid(), 'classification', %s, 'probe-1', "
            "'https://example.invalid/probe', repeat('0', 64), 'none') ON CONFLICT DO NOTHING",
            (HARNESS_MODEL,),
        )
        row = conn.execute(
            "SELECT id FROM ml_models WHERE name = %s AND version = 'probe-1'", (HARNESS_MODEL,)
        ).fetchone()
    assert row is not None
    model_id: uuid.UUID = row[0]
    return model_id


def ticket_with_analysis(ctx: Ctx) -> uuid.UUID:
    """A ticket with one stored analysis suggesting payment_issues (a default category)."""
    ticket_id = new_ticket(ctx)
    analysis_id, model_id = uuid.uuid4(), harness_model_id()
    with psycopg.connect(libpq_dsn(os.environ["RESOLVEAI_TEST_DATABASE_URL"])) as conn:
        conn.execute("SELECT set_config('app.org_id', %s, true)", (str(ctx.org.id),))
        conn.execute(
            "INSERT INTO ticket_ai_analyses (id, organization_id, ticket_id, reason, status, "
            "category_label, category_confidence, category_top_k, needs_review, "
            "classifier_model_id, latency_ms) VALUES (%s, %s, %s, 'created', 'partial', "
            '\'payment_issues\', 0.9, \'[{"label": "payment_issues", "probability": 0.9}]\', '
            "false, %s, 3)",
            (analysis_id, ctx.org.id, ticket_id, model_id),
        )
    _ANALYSIS_OF[ticket_id] = analysis_id
    ctx.org.known_ids.add(analysis_id)
    return ticket_id


_NEWEST_PUBLISHED: dict[uuid.UUID, uuid.UUID] = {}  # organisation -> its newest published article


def new_article(ctx: Ctx, *, publish: bool = False) -> uuid.UUID:
    """A draft article of ctx.org (P7-T1), published when asked (agents can then read it)."""
    response = ctx.client.post(
        f"{API}/kb/articles",
        json={"title": "Refund policy", "body_markdown": "## Refunds\nWithin 30 days."},
        headers=ctx.org.admin.headers,
    )
    assert response.status_code == 201, response.text
    article_id = uuid.UUID(response.json()["id"])
    ctx.org.known_ids.add(article_id)
    if publish:
        published = ctx.client.post(
            f"{API}/kb/articles/{article_id}/publish",
            headers={**ctx.org.admin.headers, "If-Match": '"1"'},
        )
        assert published.status_code == 200, published.text
        _NEWEST_PUBLISHED[ctx.org.id] = article_id
    return article_id


def published_article(ctx: Ctx) -> uuid.UUID:
    return new_article(ctx, publish=True)


def article_snapshot(ctx: Ctx, article_id: uuid.UUID) -> dict[str, Any] | None:
    response = ctx.client.get(f"{API}/kb/articles/{article_id}", headers=ctx.org.admin.headers)
    if response.status_code == 404:
        return None
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


_INDEXED: dict[uuid.UUID, uuid.UUID] = {}  # organisation -> a published article with a chunk


def indexed_article(ctx: Ctx) -> uuid.UUID:
    """A published article with one chunk (inserted directly: keyword search needs no model)."""
    article_id = published_article(ctx)
    with psycopg.connect(libpq_dsn(os.environ["RESOLVEAI_TEST_DATABASE_URL"])) as conn:
        conn.execute("SELECT set_config('app.org_id', %s, true)", (str(ctx.org.id),))
        conn.execute(
            "INSERT INTO knowledge_chunks (id, organization_id, article_id, article_version, "
            "chunk_index, heading_path, content, token_count, embedding, model_id) "
            "SELECT gen_random_uuid(), %s, id, version, 0, 'Refunds', "
            "'Payment fails at checkout: refunds within 30 days.', 9, "
            "array_fill(0.1::real, ARRAY[384])::vector, %s FROM knowledge_articles WHERE id = %s",
            (ctx.org.id, harness_model_id(), article_id),
        )
    _INDEXED[ctx.org.id] = article_id
    return article_id


def _search_kb(ctx: Ctx) -> "Call":
    indexed_article(ctx)
    return Call("GET", f"{API}/kb/search?q=checkout")


def ticket_with_kb_article(ctx: Ctx) -> uuid.UUID:
    """A ticket ("Payment fails at checkout") and an indexed article that matches it (the
    organisation's first ticket: see ``stored_suggestion``)."""
    indexed_article(ctx)
    return ctx.org.ticket_ids[0]


def _list_articles(ctx: Ctx) -> "Call":
    published_article(ctx)  # newest first: the positive control is on the first page
    return Call("GET", f"{API}/kb/articles")


def stored_suggestion(ctx: Ctx) -> uuid.UUID:
    """A reply suggestion of ctx.org's agent (P7-T5), stored directly (no model needed).

    On the organisation's first ticket: new tickets would push the customer's own tickets off the
    first page of the portal list."""
    ticket_id = ctx.org.ticket_ids[0]
    suggestion = uuid.uuid4()
    with psycopg.connect(libpq_dsn(os.environ["RESOLVEAI_TEST_DATABASE_URL"])) as conn:
        conn.execute("SELECT set_config('app.org_id', %s, true)", (str(ctx.org.id),))
        conn.execute(
            "INSERT INTO ai_response_suggestions (id, organization_id, ticket_id, requested_by, "
            "query_text, outcome, llm_model, prompt_version, latency_ms) "
            "VALUES (%s, %s, %s, %s, 'Payment fails', 'insufficient_context', 'none', "
            "'reply-v1', 5)",
            (suggestion, ctx.org.id, ticket_id, ctx.org.agent.user_id),
        )
    ctx.org.known_ids.add(suggestion)
    return suggestion


def suggestion_snapshot(ctx: Ctx, suggestion_id: uuid.UUID) -> dict[str, Any] | None:
    response = ctx.client.get(
        f"{API}/reply-suggestions/{suggestion_id}", headers=ctx.org.agent.headers
    )
    if response.status_code == 404:
        return None
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


_PRIORITY_OF: dict[uuid.UUID, str] = {}  # ticket id -> recommended level (apply-priority route)


def ticket_with_priority(ctx: Ctx) -> uuid.UUID:
    """A ticket with a stored analysis and the level the API currently recommends (P6-T4)."""
    ticket_id = ticket_with_analysis(ctx)
    response = ctx.client.get(
        f"{API}/tickets/{ticket_id}/ai-analysis", headers=ctx.org.admin.headers
    )
    assert response.status_code == 200, response.text
    _PRIORITY_OF[ticket_id] = response.json()["priority"]["level"]
    return ticket_id


def _apply_priority_call(ticket_id: uuid.UUID) -> "Call":
    # Unknown ticket ids (cross-organisation probes) get a random analysis id: still a 404.
    return Call(
        "POST",
        f"{API}/tickets/{ticket_id}/ai-analysis/apply-priority",
        {
            "analysis_id": str(_ANALYSIS_OF.get(ticket_id, uuid.uuid4())),
            "level": _PRIORITY_OF.get(ticket_id, "low"),
        },
        {"If-Match": '"1"'},
    )


_LINK_TARGET_OF: dict[uuid.UUID, uuid.UUID] = {}  # ticket id -> another ticket (link routes)


def ticket_with_link_target(ctx: Ctx) -> uuid.UUID:
    """The organisation's first ticket, with its second as the link target (P6-T3).

    Reuses the fixture's tickets: new ones would push the customer's own tickets off the first
    page of the portal list. Confirming and rejecting the same pair again is idempotent (200).
    """
    ticket_id, target = ctx.org.ticket_ids[0], ctx.org.ticket_ids[1]
    _LINK_TARGET_OF[ticket_id] = target
    return ticket_id


def ticket_with_link(ctx: Ctx) -> uuid.UUID:
    """A ticket with a confirmed duplicate link to another ticket of the same organisation."""
    ticket_id = ticket_with_link_target(ctx)
    response = ctx.client.post(
        f"{API}/tickets/{ticket_id}/links",
        json={"target_ticket_id": str(_LINK_TARGET_OF[ticket_id])},
        headers=ctx.org.admin.headers,
    )
    assert response.status_code == 200, response.text
    ctx.org.known_ids.add(uuid.UUID(response.json()["id"]))
    return ticket_id


def _link_call(path: str) -> Callable[[uuid.UUID], "Call"]:
    def call(ticket_id: uuid.UUID) -> Call:
        # Unknown ticket ids (cross-organisation probes) get a random target: still a 404.
        target = _LINK_TARGET_OF.get(ticket_id, uuid.uuid4())
        return Call("POST", f"{API}/tickets/{ticket_id}/{path}", {"target_ticket_id": str(target)})

    return call


def _apply_call(ticket_id: uuid.UUID) -> "Call":
    # Unknown ticket ids (cross-organisation probes) get a random analysis id: still a 404.
    analysis = _ANALYSIS_OF.get(ticket_id, uuid.uuid4())
    return Call(
        "POST",
        f"{API}/tickets/{ticket_id}/ai-analysis/apply",
        {"analysis_id": str(analysis)},
        {"If-Match": '"1"'},
    )


def ticket_snapshot(ctx: Ctx, ticket_id: uuid.UUID) -> dict[str, Any] | None:
    response = ctx.client.get(f"{API}/tickets/{ticket_id}", headers=ctx.org.admin.headers)
    if response.status_code == 404:
        return None
    assert response.status_code == 200, response.text
    return dict(response.json())


def customer_ticket_snapshot(ctx: Ctx, ticket_id: uuid.UUID) -> dict[str, Any] | None:
    """The ticket as its customer sees it, feedback included (P3-T6)."""
    response = ctx.client.get(f"{API}/portal/tickets/{ticket_id}", headers=ctx.org.customer.headers)
    if response.status_code == 404:
        return None
    assert response.status_code == 200, response.text
    return dict(response.json())


def customer_with_ticket(ctx: Ctx) -> uuid.UUID:
    """The customer profile id of ctx.org's customer, who has at least one ticket (P4-T3b)."""
    ticket = ticket_snapshot(ctx, new_ticket(ctx))
    assert ticket is not None
    customer_id = uuid.UUID(ticket["customer"]["id"])
    ctx.org.known_ids.add(customer_id)
    return customer_id


def customer_profile_snapshot(ctx: Ctx, customer_id: uuid.UUID) -> dict[str, Any] | None:
    response = ctx.client.get(f"{API}/customers/{customer_id}", headers=ctx.org.admin.headers)
    if response.status_code == 404:
        return None
    assert response.status_code == 200, response.text
    return dict(response.json())


def new_category(ctx: Ctx) -> uuid.UUID:
    response = ctx.client.post(
        f"{API}/ticket-categories",
        json={"key": fresh_category_key(), "name": "Harness category"},
        headers=ctx.org.admin.headers,
    )
    assert response.status_code == 201, response.text
    category_id = uuid.UUID(response.json()["id"])
    ctx.org.known_ids.add(category_id)
    return category_id


def category_snapshot(ctx: Ctx, category_id: uuid.UUID) -> dict[str, Any] | None:
    response = ctx.client.get(f"{API}/ticket-categories", headers=ctx.org.admin.headers)
    assert response.status_code == 200, response.text
    return next((dict(c) for c in response.json() if c["id"] == str(category_id)), None)


# P9-T1: SLA policies the harness made, per organisation (the list's positive control).
_SLA_POLICIES: dict[uuid.UUID, set[uuid.UUID]] = {}


def new_sla_policy(ctx: Ctx) -> uuid.UUID:
    """A policy for a fresh category, so it never collides with another active one."""
    response = ctx.client.post(
        f"{API}/sla-policies",
        json={
            "name": "Harness SLA",
            "priority": "low",
            "category_id": str(new_category(ctx)),
            "first_response_minutes": 60,
            "resolution_minutes": 480,
        },
        headers=ctx.org.admin.headers,
    )
    assert response.status_code == 201, response.text
    policy_id = uuid.UUID(response.json()["id"])
    ctx.org.known_ids.add(policy_id)
    _SLA_POLICIES.setdefault(ctx.org.id, set()).add(policy_id)
    return policy_id


def sla_policy_snapshot(ctx: Ctx, policy_id: uuid.UUID) -> dict[str, Any] | None:
    response = ctx.client.get(f"{API}/sla-policies", headers=ctx.org.admin.headers)
    assert response.status_code == 200, response.text
    return next((dict(p) for p in response.json() if p["id"] == str(policy_id)), None)


def _list_sla_policies(ctx: Ctx) -> "Call":
    new_sla_policy(ctx)
    return Call("GET", f"{API}/sla-policies")


def _sla_policy_ids(org: Org, role: str) -> set[uuid.UUID]:
    return set(_SLA_POLICIES.get(org.id, set()))


def _create_sla_policy(ctx: Ctx) -> "Call":
    return Call(
        "POST",
        f"{API}/sla-policies",
        {
            "name": "Harness SLA",
            "priority": "high",
            "category_id": str(new_category(ctx)),
            "first_response_minutes": 30,
            "resolution_minutes": 240,
        },
    )


def _workload_ids(org: Org, role: str) -> set[uuid.UUID]:
    """P9-T3 workload view: the organisation's active staff."""
    return {org.admin.user_id, org.agent.user_id}


def _profile_snapshot(ctx: Ctx, user_id: uuid.UUID) -> dict[str, Any] | None:
    response = ctx.client.get(f"{API}/workload", headers=ctx.org.admin.headers)
    assert response.status_code == 200, response.text
    return next((dict(r) for r in response.json() if r["user_id"] == str(user_id)), None)


PROFILE_BODY = {"max_open_tickets": 7, "is_available": True, "skills": []}


_INSIGHTS: dict[uuid.UUID, set[uuid.UUID]] = {}
_INSIGHT_DAYS = iter(range(10_000))


def new_insight(ctx: Ctx) -> uuid.UUID:
    """P10-T3: insights come only from the detectors, so the harness inserts one directly (as
    the owner, scoped to the organisation), each with its own current period."""
    insight, offset = uuid.uuid4(), next(_INSIGHT_DAYS)
    with psycopg.connect(libpq_dsn(os.environ["RESOLVEAI_TEST_MIGRATION_DATABASE_URL"])) as conn:
        conn.execute("SELECT set_config('app.org_id', %s, true)", (str(ctx.org.id),))
        conn.execute(
            "INSERT INTO business_insights (id, organization_id, insight_type, metric, scope_key, "
            "current_start, current_end, baseline_start, baseline_end, current_value, "
            "baseline_value, score, evidence, narrative, detector_version) VALUES (%s, %s, "
            "'volume_spike', 'tickets_created', 'all', "
            "date '2020-03-01' + %s, date '2020-03-07' + %s, date '2020-02-01' + %s, "
            "date '2020-02-28' + %s, 40, 10, 5, '{}'::jsonb, 'Tickets rose.', 'harness')",
            (insight, ctx.org.id, offset, offset, offset, offset),
        )
    ctx.org.known_ids.add(insight)
    _INSIGHTS.setdefault(ctx.org.id, set()).add(insight)
    return insight


def insight_snapshot(ctx: Ctx, insight_id: uuid.UUID) -> dict[str, Any] | None:
    response = ctx.client.get(f"{API}/insights/{insight_id}", headers=ctx.org.admin.headers)
    if response.status_code == 404:
        return None
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _list_insights(ctx: Ctx) -> "Call":
    new_insight(ctx)
    return Call("GET", f"{API}/insights")


def _insight_ids(org: Org, role: str) -> set[uuid.UUID]:
    return set(_INSIGHTS.get(org.id, set()))


def fresh_category_key() -> str:
    return f"harness_{uuid.uuid4().hex[:12]}"


def if_match(version: int) -> dict[str, str]:
    return {"If-Match": f'"{version}"'}


NEW_TICKET = {
    "subject": "Delivery never arrived",
    "description": "My parcel was marked delivered but nothing came to my door.",
}
READ_OWN = frozenset({"tickets.read.own"})
READ_ALL = frozenset({"tickets.read.all"})
UPDATE = frozenset({"tickets.update"})
SETTINGS = frozenset({"settings.manage"})
AI_READ = frozenset({"ai.view", "tickets.read.all"})
AI_CHANGE = frozenset({"ai.view", "tickets.read.all", "tickets.update"})
KB_READ = frozenset({"kb.read"})
KB_MANAGE = frozenset({"kb.manage"})
ASSIST = frozenset({"ai.suggest_reply", "tickets.read.all", "kb.read"})
ANALYTICS = frozenset({"analytics.view"})


# P11 imports ---------------------------------------------------------------------------------

IMPORTS = frozenset({"imports.manage"})
_IMPORTS: dict[uuid.UUID, set[uuid.UUID]] = {}
_IMPORT_HEADERS = ["Subject", "Description", "Email", "Created", "Org"]
_IMPORT_MAPPING = {"subject": "Subject", "description": "Description",
                   "customer_email": "Email", "created_at": "Created"}  # fmt: skip


def _import_csv(org: Org) -> bytes:
    return (
        ",".join(_IMPORT_HEADERS) + f"\nHello,World,h@example.com,2025-01-01,{org.id}\n"
    ).encode()


def _new_import(ctx: Ctx, status: str) -> uuid.UUID:
    """P11: an import job in ``status`` (owner insert: uploads are rate limited, and the dry run
    belongs to the worker), with one stored row issue whose values carry the organisation's id,
    so the error report has something of this organisation to show (leak-check control)."""
    job = uuid.uuid4()
    content = _import_csv(ctx.org)
    with psycopg.connect(libpq_dsn(os.environ["RESOLVEAI_TEST_MIGRATION_DATABASE_URL"])) as conn:
        conn.execute("SELECT set_config('app.org_id', %s, true)", (str(ctx.org.id),))
        if status == "ready":  # one running import per organisation: start needs a free slot
            conn.execute(
                "UPDATE import_jobs SET status = 'cancelled', file_content = NULL "
                "WHERE organization_id = %s AND status = 'importing'",
                (ctx.org.id,),
            )
        conn.execute(
            "INSERT INTO import_jobs (id, organization_id, uploaded_by, original_filename, "
            "file_size, file_sha256, file_content, encoding, delimiter, headers, preview, "
            "total_rows, column_mapping, status, valid_rows) VALUES (%s, %s, %s, 'h.csv', %s, "
            "sha256(%s), %s, 'utf-8', ',', %s::jsonb, '[]'::jsonb, 1, %s::jsonb, %s, 1)",
            (job, ctx.org.id, ctx.org.admin.user_id, len(content), content, content,
             json.dumps(_IMPORT_HEADERS), json.dumps(_IMPORT_MAPPING), status),
        )  # fmt: skip
        conn.execute(
            "INSERT INTO import_row_errors (id, organization_id, import_job_id, row_number, kind, "
            "errors, raw_row) VALUES (%s, %s, %s, 2, 'error', "
            '\'[{"field": "row", "message": "probe"}]\'::jsonb, %s::jsonb)',
            (uuid.uuid4(), ctx.org.id, job, json.dumps({"Org": str(ctx.org.id)})),
        )
    ctx.org.known_ids.add(job)
    _IMPORTS.setdefault(ctx.org.id, set()).add(job)
    return job


def new_import(ctx: Ctx) -> uuid.UUID:
    return _new_import(ctx, "uploaded")


def new_ready_import(ctx: Ctx) -> uuid.UUID:
    return _new_import(ctx, "ready")


def import_snapshot(ctx: Ctx, job_id: uuid.UUID) -> dict[str, Any] | None:
    response = ctx.client.get(f"{API}/imports/{job_id}", headers=ctx.org.admin.headers)
    if response.status_code == 404:
        return None
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _list_imports(ctx: Ctx) -> "Call":
    new_import(ctx)
    return Call("GET", f"{API}/imports")


def _import_ids(org: Org, role: str) -> set[uuid.UUID]:
    return set(_IMPORTS.get(org.id, set()))


def _upload_import(ctx: Ctx) -> "Call":
    return Call("POST", f"{API}/imports?filename=h.csv", content=_import_csv(ctx.org),
                headers={"Content-Type": "text/csv"})  # fmt: skip


# P3-T5 attachments ------------------------------------------------------------------------


def attachment_content(org: Org) -> bytes:
    """A harness file names its organisation: the positive control of the download leak check."""
    return f"Harness attachment of organisation {org.id}\n".encode()


def new_attachment(ctx: Ctx) -> uuid.UUID:
    """A fresh ticket of ctx.org's customer created with one text file; the file's id."""
    created = ctx.client.post(
        f"{API}/portal/tickets",
        data=NEW_TICKET,
        files=[("files", ("harness.txt", attachment_content(ctx.org), "text/plain"))],
        headers=ctx.org.customer.headers,
    )
    assert created.status_code == 201, created.text
    ticket_id = uuid.UUID(created.json()["id"])
    thread = ctx.client.get(
        f"{API}/portal/tickets/{ticket_id}/messages", headers=ctx.org.customer.headers
    )
    assert thread.status_code == 200, thread.text
    message = thread.json()["items"][0]
    attachment_id = uuid.UUID(message["attachments"][0]["id"])
    ctx.org.known_ids |= {ticket_id, uuid.UUID(message["id"]), attachment_id}
    return attachment_id


def attachment_snapshot(ctx: Ctx, attachment_id: uuid.UUID) -> dict[str, Any] | None:
    response = ctx.client.get(
        f"{API}/attachments/{attachment_id}/download", headers=ctx.org.admin.headers
    )
    if response.status_code == 404:
        return None
    assert response.status_code == 200, response.text
    return {"content": response.content, "type": response.headers["content-type"]}


def _organisation_id(org: Org, role: str) -> set[uuid.UUID]:
    return {org.id}


def _ticket_ids(org: Org, role: str) -> set[uuid.UUID]:
    return set(org.ticket_ids)


def _category_ids(org: Org, role: str) -> set[uuid.UUID]:
    return set(org.category_ids)


def _get(path: str) -> Callable[[Ctx], Call]:
    return lambda ctx: Call("GET", path)


def _staff_user_ids(org: Org, role: str) -> set[uuid.UUID]:
    """Analytics agent table (P8-T2): the organisation's staff, by user id."""
    return {org.admin.user_id, org.agent.user_id}


def _notification_ids(org: Org, role: str) -> set[uuid.UUID]:
    """The caller's own notifications (customers get none: the routes are staff only)."""
    return set(org.notification_ids.get(role, set()))


# --------------------------------------------------------------- expected role permissions

# SECURITY_DESIGN.md §3, written out by hand. The matrix tests compare the application and the
# database against THIS, never against what the application reports about itself, so a seed or
# code change that grants a role more (or less) than the design is a test failure.
_AGENT_PERMISSIONS = frozenset(
    {
        "tickets.read.all",
        "tickets.update",
        "tickets.assign.self",
        "tickets.escalate",
        "messages.internal",
        "ai.view",
        "ai.suggest_reply",
        "kb.read",
    }
)
EXPECTED_PERMISSIONS: dict[str, frozenset[str]] = {
    "customer": frozenset({"tickets.create", "tickets.read.own"}),
    "agent": _AGENT_PERMISSIONS,
    "admin": _AGENT_PERMISSIONS
    | {
        "tickets.assign.any",
        "kb.manage",
        "analytics.view",
        "insights.view",
        "users.manage",
        "settings.manage",
        "imports.manage",
        "audit.view",
        "ml.view",
    },
}


def role_may_call(route: "Route", role: str) -> bool:
    """Whether ``role`` may call ``route`` according to the design (not the application)."""
    return route.permissions <= EXPECTED_PERMISSIONS[role]


# ------------------------------------------------------------------------------ the routes

ROUTES: tuple[Route, ...] = (
    # Health (unversioned, used by hosting platforms).
    Route("GET", "/health", Access.PUBLIC),
    Route("GET", "/health/ready", Access.PUBLIC),
    # Lite profile (P13): no token; a shared secret, and 404 unless inline jobs are configured.
    Route("POST", "/internal/cron/{job}", Access.PUBLIC),
    # Pre-authentication auth endpoints (rate limited; tested in test_auth_endpoints.py).
    Route("POST", f"{API}/auth/organizations", Access.PUBLIC),
    Route("POST", f"{API}/auth/register", Access.PUBLIC),
    Route("POST", f"{API}/auth/login", Access.PUBLIC),
    Route("POST", f"{API}/auth/refresh", Access.PUBLIC),
    Route("POST", f"{API}/auth/logout", Access.PUBLIC),
    Route("POST", f"{API}/auth/invitations/accept", Access.PUBLIC),
    # Any authenticated principal.
    Route(
        "GET",
        f"{API}/auth/me",
        Access.AUTHENTICATED,
        prepare=lambda ctx: Call("GET", f"{API}/auth/me"),
        own_ids=lambda org, role: {org.id, org.principals[role].user_id},
    ),
    # P2-T5 user management (users.manage).
    Route(
        "GET",
        f"{API}/users",
        Access.PROTECTED,
        USERS_MANAGE,
        prepare=lambda ctx: Call("GET", f"{API}/users"),
        own_ids=lambda org, role: {org.admin.user_id, org.agent.user_id},
        paginated=True,
    ),
    Route(
        "PATCH",
        f"{API}/users/{{user_id}}",
        Access.PROTECTED,
        USERS_MANAGE,
        resource=Resource(
            create=new_staff_id,
            call=lambda user_id: Call("PATCH", f"{API}/users/{user_id}", {"status": "disabled"}),
            snapshot=lambda ctx, user_id: listed_item(ctx, "/users", user_id),
        ),
    ),
    Route(
        "GET",
        f"{API}/roles",
        Access.PROTECTED,
        USERS_MANAGE,
        prepare=lambda ctx: Call("GET", f"{API}/roles"),
        no_tenant_data=True,  # system roles only until custom roles exist (FR-1.10)
    ),
    Route(
        "POST",
        f"{API}/invitations",
        Access.PROTECTED,
        USERS_MANAGE,
        success=201,
        prepare=lambda ctx: Call(
            "POST", f"{API}/invitations", {"email": fresh_email(), "role": "agent"}
        ),
    ),
    Route(
        "GET",
        f"{API}/invitations",
        Access.PROTECTED,
        USERS_MANAGE,
        prepare=lambda ctx: Call("GET", f"{API}/invitations"),
        own_ids=lambda org, role: (
            {org.pending_invitation_id} if org.pending_invitation_id else set()
        ),
        paginated=True,
    ),
    Route(
        "DELETE",
        f"{API}/invitations/{{invitation_id}}",
        Access.PROTECTED,
        USERS_MANAGE,
        success=204,
        resource=Resource(
            create=new_invitation_id,
            call=lambda invitation_id: Call("DELETE", f"{API}/invitations/{invitation_id}"),
            snapshot=lambda ctx, invitation_id: listed_item(ctx, "/invitations", invitation_id),
        ),
    ),
    # P3-T3 customer portal: one permission per route, called by customers (D-P3T3-1).
    Route(
        "POST",
        f"{API}/portal/tickets",
        Access.PROTECTED,
        frozenset({"tickets.create"}),
        success=201,
        prepare=lambda ctx: Call("POST", f"{API}/portal/tickets", NEW_TICKET),
        actor="customer",
    ),
    Route(
        "GET",
        f"{API}/portal/tickets",
        Access.PROTECTED,
        READ_OWN,
        prepare=lambda ctx: Call("GET", f"{API}/portal/tickets"),
        own_ids=_ticket_ids,
        paginated=True,
        actor="customer",
    ),
    Route(
        "GET",
        f"{API}/portal/tickets/{{ticket_id}}",
        Access.PROTECTED,
        READ_OWN,
        resource=Resource(
            create=new_ticket,
            call=lambda tid: Call("GET", f"{API}/portal/tickets/{tid}"),
            snapshot=ticket_snapshot,
        ),
        actor="customer",
    ),
    Route(
        "GET",
        f"{API}/portal/tickets/{{ticket_id}}/messages",
        Access.PROTECTED,
        READ_OWN,
        resource=Resource(
            create=ticket_with_reply,
            call=lambda tid: Call("GET", f"{API}/portal/tickets/{tid}/messages"),
            snapshot=ticket_snapshot,
        ),
        paginated=True,
        actor="customer",
    ),
    Route(
        "POST",
        f"{API}/portal/tickets/{{ticket_id}}/messages",
        Access.PROTECTED,
        READ_OWN,
        success=201,
        resource=Resource(
            create=new_ticket,
            call=lambda tid: Call(
                "POST", f"{API}/portal/tickets/{tid}/messages", {"body": "Still broken."}
            ),
            snapshot=ticket_snapshot,
        ),
        actor="customer",
    ),
    Route(
        "POST",
        f"{API}/portal/tickets/{{ticket_id}}/reopen",
        Access.PROTECTED,
        READ_OWN,
        resource=Resource(
            create=resolved_ticket,
            call=lambda tid: Call(
                "POST", f"{API}/portal/tickets/{tid}/reopen", {"message": "It broke again."}
            ),
            snapshot=ticket_snapshot,
        ),
        actor="customer",
    ),
    Route(
        "POST",
        f"{API}/portal/tickets/{{ticket_id}}/close",
        Access.PROTECTED,
        READ_OWN,
        resource=Resource(
            create=resolved_ticket,
            call=lambda tid: Call("POST", f"{API}/portal/tickets/{tid}/close"),
            snapshot=ticket_snapshot,
        ),
        actor="customer",
    ),
    Route(
        "GET",
        f"{API}/portal/attachments/{{attachment_id}}/download",
        Access.PROTECTED,
        READ_OWN,
        resource=Resource(
            create=new_attachment,
            call=lambda aid: Call("GET", f"{API}/portal/attachments/{aid}/download"),
            snapshot=attachment_snapshot,
        ),
        own_ids=_organisation_id,
        binary=True,
        actor="customer",
    ),
    Route(
        "POST",
        f"{API}/portal/tickets/{{ticket_id}}/feedback",
        Access.PROTECTED,
        READ_OWN,
        success=201,
        resource=Resource(
            create=resolved_ticket,
            call=lambda tid: Call(
                "POST", f"{API}/portal/tickets/{tid}/feedback", {"rating": 5, "comment": "Thanks"}
            ),
            snapshot=customer_ticket_snapshot,
        ),
        actor="customer",
    ),
    Route(
        "GET",
        f"{API}/portal/categories",
        Access.PROTECTED,
        frozenset({"tickets.create"}),
        prepare=lambda ctx: Call("GET", f"{API}/portal/categories"),
        own_ids=_category_ids,
        actor="customer",
    ),
    # P3-T3 staff ticket routes. Changes carry If-Match (D-P3T3-3); fresh tickets are version 1.
    Route(
        "GET",
        f"{API}/tickets",
        Access.PROTECTED,
        READ_ALL,
        prepare=lambda ctx: Call("GET", f"{API}/tickets"),
        own_ids=_ticket_ids,
        paginated=True,
    ),
    Route(
        "GET",
        f"{API}/tickets/{{ticket_id}}",
        Access.PROTECTED,
        READ_ALL,
        resource=Resource(
            create=new_ticket,
            call=lambda tid: Call("GET", f"{API}/tickets/{tid}"),
            snapshot=ticket_snapshot,
        ),
    ),
    Route(
        "PATCH",
        f"{API}/tickets/{{ticket_id}}",
        Access.PROTECTED,
        UPDATE,
        resource=Resource(
            create=new_ticket,
            call=lambda tid: Call(
                "PATCH", f"{API}/tickets/{tid}", {"priority": "high"}, if_match(1)
            ),
            snapshot=ticket_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/tickets/{{ticket_id}}/status",
        Access.PROTECTED,
        UPDATE,
        resource=Resource(
            create=new_ticket,
            call=lambda tid: Call(
                "POST", f"{API}/tickets/{tid}/status", {"status": "in_progress"}, if_match(1)
            ),
            snapshot=ticket_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/tickets/{{ticket_id}}/assign",
        Access.PROTECTED,
        frozenset({"tickets.assign.self"}),
        resource=Resource(
            create=new_ticket,
            call=lambda tid: Call(
                "POST", f"{API}/tickets/{tid}/assign", {"assignee_id": "me"}, if_match(1)
            ),
            snapshot=ticket_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/tickets/{{ticket_id}}/escalate",
        Access.PROTECTED,
        frozenset({"tickets.escalate"}),
        resource=Resource(
            create=new_ticket,
            call=lambda tid: Call(
                "POST", f"{API}/tickets/{tid}/escalate", {"reason": "VIP customer"}, if_match(1)
            ),
            snapshot=ticket_snapshot,
        ),
    ),
    Route(
        "GET",
        f"{API}/tickets/{{ticket_id}}/messages",
        Access.PROTECTED,
        READ_ALL,
        resource=Resource(
            create=ticket_with_reply,
            call=lambda tid: Call("GET", f"{API}/tickets/{tid}/messages"),
            snapshot=ticket_snapshot,
        ),
        paginated=True,
    ),
    Route(
        "POST",
        f"{API}/tickets/{{ticket_id}}/messages",
        Access.PROTECTED,
        UPDATE,
        success=201,
        resource=Resource(
            create=new_ticket,
            call=lambda tid: Call(
                "POST", f"{API}/tickets/{tid}/messages", {"body": "We are on it."}
            ),
            snapshot=ticket_snapshot,
        ),
    ),
    Route(
        "GET",
        f"{API}/tickets/{{ticket_id}}/events",
        Access.PROTECTED,
        READ_ALL,
        resource=Resource(
            create=ticket_with_history,
            call=lambda tid: Call("GET", f"{API}/tickets/{tid}/events"),
            snapshot=ticket_snapshot,
        ),
        paginated=True,
    ),
    Route(
        "GET",
        f"{API}/attachments/{{attachment_id}}/download",
        Access.PROTECTED,
        READ_ALL,
        resource=Resource(
            create=new_attachment,
            call=lambda aid: Call("GET", f"{API}/attachments/{aid}/download"),
            snapshot=attachment_snapshot,
        ),
        own_ids=_organisation_id,
        binary=True,
    ),
    # P5-T8 AI triage: analyses, re-runs, apply; organisation AI settings --------------------
    Route(
        "GET",
        f"{API}/tickets/{{ticket_id}}/ai-analysis",
        Access.PROTECTED,
        AI_READ,
        resource=Resource(
            create=ticket_with_analysis,
            call=lambda tid: Call("GET", f"{API}/tickets/{tid}/ai-analysis?all=true"),
            snapshot=ticket_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/tickets/{{ticket_id}}/ai-analysis/rerun",
        Access.PROTECTED,
        AI_CHANGE,
        success=202,
        resource=Resource(
            create=new_ticket,
            call=lambda tid: Call("POST", f"{API}/tickets/{tid}/ai-analysis/rerun"),
            snapshot=ticket_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/tickets/{{ticket_id}}/ai-analysis/apply",
        Access.PROTECTED,
        AI_CHANGE,
        resource=Resource(create=ticket_with_analysis, call=_apply_call, snapshot=ticket_snapshot),
    ),
    # P6-T3 similar tickets and links (FR-5.2 to FR-5.4) ------------------------------------
    Route(
        "GET",
        f"{API}/tickets/{{ticket_id}}/similar",
        Access.PROTECTED,
        AI_READ,
        resource=Resource(
            create=lambda ctx: ctx.org.ticket_ids[0],
            call=lambda tid: Call("GET", f"{API}/tickets/{tid}/similar"),
            snapshot=ticket_snapshot,
        ),
    ),
    Route(
        "GET",
        f"{API}/tickets/{{ticket_id}}/links",
        Access.PROTECTED,
        READ_ALL,
        resource=Resource(
            create=ticket_with_link,
            call=lambda tid: Call("GET", f"{API}/tickets/{tid}/links"),
            snapshot=ticket_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/tickets/{{ticket_id}}/links",
        Access.PROTECTED,
        READ_ALL | UPDATE,
        resource=Resource(
            create=ticket_with_link_target, call=_link_call("links"), snapshot=ticket_snapshot
        ),
    ),
    Route(
        "POST",
        f"{API}/tickets/{{ticket_id}}/links/reject",
        Access.PROTECTED,
        READ_ALL | UPDATE,
        resource=Resource(
            create=ticket_with_link_target,
            call=_link_call("links/reject"),
            snapshot=ticket_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/tickets/{{ticket_id}}/ai-analysis/apply-priority",
        Access.PROTECTED,
        AI_CHANGE,
        resource=Resource(
            create=ticket_with_priority, call=_apply_priority_call, snapshot=ticket_snapshot
        ),
    ),
    # P7-T1 knowledge base articles (FR-6.1) ----------------------------------------------------
    Route(
        "GET",
        f"{API}/kb/articles",
        Access.PROTECTED,
        KB_READ,
        prepare=_list_articles,
        own_ids=lambda org, role: {_NEWEST_PUBLISHED[org.id]},
        paginated=True,
    ),
    # P7-T2 search (FR-6.2, FR-6.3) ------------------------------------------------------------
    Route(
        "GET",
        f"{API}/kb/search",
        Access.PROTECTED,
        KB_READ,
        prepare=_search_kb,
        own_ids=lambda org, role: {_INDEXED[org.id]},
    ),
    Route(
        "GET",
        f"{API}/tickets/{{ticket_id}}/kb-suggestions",
        Access.PROTECTED,
        KB_READ | READ_ALL,
        resource=Resource(
            create=ticket_with_kb_article,
            call=lambda tid: Call("GET", f"{API}/tickets/{tid}/kb-suggestions"),
            snapshot=ticket_snapshot,
        ),
    ),
    # P7-T5 reply suggestions (FR-6.4 to FR-6.7) -------------------------------------------------
    Route(
        "POST",
        f"{API}/tickets/{{ticket_id}}/reply-suggestions",
        Access.PROTECTED,
        ASSIST,
        success=201,
        resource=Resource(
            create=lambda ctx: ctx.org.ticket_ids[0],
            call=lambda tid: Call("POST", f"{API}/tickets/{tid}/reply-suggestions"),
            snapshot=ticket_snapshot,
        ),
    ),
    Route(
        "GET",
        f"{API}/reply-suggestions/{{suggestion_id}}",
        Access.PROTECTED,
        ASSIST,
        resource=Resource(
            create=stored_suggestion,
            call=lambda sid: Call("GET", f"{API}/reply-suggestions/{sid}"),
            snapshot=suggestion_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/reply-suggestions/{{suggestion_id}}/decision",
        Access.PROTECTED,
        ASSIST,
        resource=Resource(
            create=stored_suggestion,
            call=lambda sid: Call(
                "POST", f"{API}/reply-suggestions/{sid}/decision", {"status": "discarded"}
            ),
            snapshot=suggestion_snapshot,
        ),
    ),
    Route(
        "GET",
        f"{API}/kb/article-counts",
        Access.PROTECTED,
        KB_MANAGE,
        prepare=lambda ctx: Call("GET", f"{API}/kb/article-counts"),
        no_tenant_data=True,
    ),
    Route(
        "POST",
        f"{API}/kb/articles",
        Access.PROTECTED,
        KB_MANAGE,
        success=201,
        prepare=lambda ctx: Call("POST", f"{API}/kb/articles", {"title": "Probe article"}),
    ),
    Route(
        "GET",
        f"{API}/kb/articles/{{article_id}}",
        Access.PROTECTED,
        KB_READ,
        resource=Resource(
            create=published_article,
            call=lambda aid: Call("GET", f"{API}/kb/articles/{aid}"),
            snapshot=article_snapshot,
        ),
    ),
    Route(
        "PATCH",
        f"{API}/kb/articles/{{article_id}}",
        Access.PROTECTED,
        KB_MANAGE,
        resource=Resource(
            create=new_article,
            call=lambda aid: Call(
                "PATCH", f"{API}/kb/articles/{aid}", {"title": "Hacked"}, {"If-Match": '"1"'}
            ),
            snapshot=article_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/kb/articles/{{article_id}}/publish",
        Access.PROTECTED,
        KB_MANAGE,
        resource=Resource(
            create=new_article,
            call=lambda aid: Call(
                "POST", f"{API}/kb/articles/{aid}/publish", None, {"If-Match": '"1"'}
            ),
            snapshot=article_snapshot,
        ),
    ),
    Route(
        "DELETE",
        f"{API}/kb/articles/{{article_id}}",
        Access.PROTECTED,
        KB_MANAGE,
        resource=Resource(
            create=new_article,
            call=lambda aid: Call("DELETE", f"{API}/kb/articles/{aid}", None, {"If-Match": '"1"'}),
            snapshot=article_snapshot,
        ),
    ),
    Route(
        "GET",
        f"{API}/ai-settings",
        Access.PROTECTED,
        SETTINGS,
        prepare=lambda ctx: Call("GET", f"{API}/ai-settings"),
        no_tenant_data=True,
    ),
    Route(
        "PATCH",
        f"{API}/ai-settings",
        Access.PROTECTED,
        SETTINGS,
        prepare=lambda ctx: Call("PATCH", f"{API}/ai-settings", {"ai_confidence_threshold": 0.6}),
    ),
    # P8-T2 analytics (FR-7.1 to FR-7.5): admins. Summary, trends, distribution and SLA return
    # aggregates only (counts, rates, days, category keys), no identifiers; their organisation
    # scoping is proven by exact figures in test_analytics_api.py and test_analytics_metrics.py.
    *(
        Route(
            "GET",
            f"{API}/analytics/{name}",
            Access.PROTECTED,
            ANALYTICS,
            prepare=_get(f"{API}/analytics/{name}"),
            no_tenant_data=True,
        )
        for name in ("summary", "trends", "distribution", "sla")
    ),
    Route(
        "GET",
        f"{API}/analytics/agents",
        Access.PROTECTED,
        ANALYTICS,
        prepare=lambda ctx: Call("GET", f"{API}/analytics/agents"),
        own_ids=_staff_user_ids,
    ),
    Route(
        "GET",
        f"{API}/analytics/export",
        Access.PROTECTED,
        ANALYTICS,
        prepare=lambda ctx: Call("GET", f"{API}/analytics/export?report=agents"),
        own_ids=_staff_user_ids,
        binary=True,
    ),
    # P4-T4 in-app notifications (FR-2.13): staff, each their own -----------------------------
    Route(
        "GET",
        f"{API}/notifications",
        Access.PROTECTED,
        READ_ALL,
        prepare=lambda ctx: Call("GET", f"{API}/notifications"),
        own_ids=_notification_ids,
        paginated=True,
    ),
    Route(
        "GET",
        f"{API}/notifications/unread-count",
        Access.PROTECTED,
        READ_ALL,
        prepare=lambda ctx: Call("GET", f"{API}/notifications/unread-count"),
        no_tenant_data=True,
    ),
    Route(
        "POST",
        f"{API}/notifications/read",
        Access.PROTECTED,
        READ_ALL,
        prepare=lambda ctx: Call("POST", f"{API}/notifications/read", {"ids": [str(uuid.uuid4())]}),
    ),
    # P4-T3b customer profile (FR-2.12) -------------------------------------------------------
    Route(
        "GET",
        f"{API}/customers/{{customer_id}}",
        Access.PROTECTED,
        READ_ALL,
        resource=Resource(
            create=customer_with_ticket,
            call=lambda cid: Call("GET", f"{API}/customers/{cid}"),
            snapshot=customer_profile_snapshot,
        ),
    ),
    Route(
        "GET",
        f"{API}/ticket-categories",
        Access.PROTECTED,
        READ_ALL,
        prepare=lambda ctx: Call("GET", f"{API}/ticket-categories"),
        own_ids=_category_ids,
    ),
    Route(
        "POST",
        f"{API}/ticket-categories",
        Access.PROTECTED,
        SETTINGS,
        success=201,
        prepare=lambda ctx: Call(
            "POST", f"{API}/ticket-categories", {"key": fresh_category_key(), "name": "Returns"}
        ),
    ),
    Route(
        "PATCH",
        f"{API}/ticket-categories/{{category_id}}",
        Access.PROTECTED,
        SETTINGS,
        resource=Resource(
            create=new_category,
            call=lambda cid: Call("PATCH", f"{API}/ticket-categories/{cid}", {"name": "Renamed"}),
            snapshot=category_snapshot,
        ),
    ),
    # P11: historical import (admins, imports.manage).
    Route(
        "GET",
        f"{API}/imports/fields",
        Access.PROTECTED,
        IMPORTS,
        prepare=_get(f"{API}/imports/fields"),
        no_tenant_data=True,
    ),
    Route("POST", f"{API}/imports", Access.PROTECTED, IMPORTS, success=201, prepare=_upload_import),
    Route(
        "GET",
        f"{API}/imports",
        Access.PROTECTED,
        IMPORTS,
        prepare=_list_imports,
        own_ids=_import_ids,
    ),
    Route(
        "GET",
        f"{API}/imports/{{import_id}}",
        Access.PROTECTED,
        IMPORTS,
        resource=Resource(
            create=new_import,
            call=lambda jid: Call("GET", f"{API}/imports/{jid}"),
            snapshot=import_snapshot,
        ),
    ),
    Route(
        "PUT",
        f"{API}/imports/{{import_id}}/mapping",
        Access.PROTECTED,
        IMPORTS,
        resource=Resource(
            create=new_import,
            call=lambda jid: Call(
                "PUT",
                f"{API}/imports/{jid}/mapping",
                {"mapping": _IMPORT_MAPPING, "options": {"day_first": False}},
            ),
            snapshot=import_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/imports/{{import_id}}/validate",
        Access.PROTECTED,
        IMPORTS,
        success=202,
        resource=Resource(
            create=new_import,
            call=lambda jid: Call("POST", f"{API}/imports/{jid}/validate"),
            snapshot=import_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/imports/{{import_id}}/start",
        Access.PROTECTED,
        IMPORTS,
        success=202,
        resource=Resource(
            create=new_ready_import,
            call=lambda jid: Call("POST", f"{API}/imports/{jid}/start"),
            snapshot=import_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/imports/{{import_id}}/cancel",
        Access.PROTECTED,
        IMPORTS,
        resource=Resource(
            create=new_import,
            call=lambda jid: Call("POST", f"{API}/imports/{jid}/cancel"),
            snapshot=import_snapshot,
        ),
    ),
    Route(
        "GET",
        f"{API}/imports/{{import_id}}/issues",
        Access.PROTECTED,
        IMPORTS,
        resource=Resource(
            create=new_import,
            call=lambda jid: Call("GET", f"{API}/imports/{jid}/issues"),
            snapshot=import_snapshot,
        ),
    ),
    Route(
        "GET",
        f"{API}/imports/{{import_id}}/errors.csv",
        Access.PROTECTED,
        IMPORTS,
        resource=Resource(
            create=new_import,
            call=lambda jid: Call("GET", f"{API}/imports/{jid}/errors.csv"),
            snapshot=import_snapshot,
        ),
        own_ids=_organisation_id,
        binary=True,
    ),
    # P10-T3: insights (admins, analytics.view).
    Route(
        "GET",
        f"{API}/insights",
        Access.PROTECTED,
        ANALYTICS,
        prepare=_list_insights,
        own_ids=_insight_ids,
    ),
    Route(
        "GET",
        f"{API}/insights/{{insight_id}}",
        Access.PROTECTED,
        ANALYTICS,
        resource=Resource(
            create=new_insight,
            call=lambda iid: Call("GET", f"{API}/insights/{iid}"),
            snapshot=insight_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/insights/{{insight_id}}/status",
        Access.PROTECTED,
        ANALYTICS,
        resource=Resource(
            create=new_insight,
            call=lambda iid: Call("POST", f"{API}/insights/{iid}/status", {"status": "dismissed"}),
            snapshot=insight_snapshot,
        ),
    ),
    Route(
        "POST",
        f"{API}/insights/run",
        Access.PROTECTED,
        ANALYTICS,
        prepare=lambda ctx: Call("POST", f"{API}/insights/run"),
    ),
    # P9-T3: workload, agent profiles and the auto-assignment switch.
    Route(
        "GET",
        f"{API}/workload",
        Access.PROTECTED,
        frozenset({"tickets.assign.any"}),
        prepare=_get(f"{API}/workload"),
        own_ids=_workload_ids,
    ),
    Route(
        "PUT",
        f"{API}/agents/{{user_id}}/profile",
        Access.PROTECTED,
        USERS_MANAGE,
        resource=Resource(
            create=lambda ctx: ctx.org.agent.user_id,
            call=lambda uid: Call("PUT", f"{API}/agents/{uid}/profile", PROFILE_BODY),
            snapshot=_profile_snapshot,
        ),
    ),
    Route(
        "GET",
        f"{API}/assignment-settings",
        Access.PROTECTED,
        SETTINGS,
        prepare=_get(f"{API}/assignment-settings"),
        no_tenant_data=True,
    ),
    Route(
        "PATCH",
        f"{API}/assignment-settings",
        Access.PROTECTED,
        SETTINGS,
        prepare=lambda ctx: Call(
            "PATCH", f"{API}/assignment-settings", {"auto_assign_enabled": False}
        ),
    ),
    # P9-T1: SLA policies; staff read them, admins manage them.
    Route(
        "GET",
        f"{API}/sla-policies",
        Access.PROTECTED,
        READ_ALL,
        prepare=_list_sla_policies,
        own_ids=_sla_policy_ids,
    ),
    Route(
        "POST",
        f"{API}/sla-policies",
        Access.PROTECTED,
        SETTINGS,
        success=201,
        prepare=_create_sla_policy,
    ),
    Route(
        "PATCH",
        f"{API}/sla-policies/{{policy_id}}",
        Access.PROTECTED,
        SETTINGS,
        resource=Resource(
            create=new_sla_policy,
            call=lambda pid: Call("PATCH", f"{API}/sla-policies/{pid}", {"name": "Renamed"}),
            snapshot=sla_policy_snapshot,
        ),
    ),
)

# Non-API routes FastAPI adds itself (interactive docs; disabled in production).
FRAMEWORK_ROUTES = frozenset({"/openapi.json", "/docs", "/docs/oauth2-redirect"})

ROUTES_BY_KEY = {route.key: route for route in ROUTES}
assert len(ROUTES_BY_KEY) == len(ROUTES), "duplicate route declaration"

# ----------------------------------------------------------------- route introspection


@dataclass(frozen=True)
class ServedRoute:
    """A route as the application really serves it, with what its dependencies enforce."""

    method: str
    path: str
    authenticates: bool  # current_context (token + session/user/pv check) is a dependency
    permissions: frozenset[str]  # union of every require(...) on the route
    dependency_names: tuple[str, ...] = field(default=())


def _effective_routes(routes: list[BaseRoute]) -> Iterator[Any]:
    """Flatten included routers.

    FastAPI 0.16x keeps included routers as lazy ``_IncludedRouter`` branches whose
    ``effective_candidates()`` yield route contexts with the full path and the ``original_route``.
    This is the only place that relies on that internal structure; test_route_inventory.py
    cross-checks the result against the public OpenAPI schema, so a FastAPI change makes the
    inventory fail loudly instead of silently finding no routes.
    """
    for route in routes:
        candidates = getattr(route, "effective_candidates", None)
        if callable(candidates):
            yield from _effective_routes(candidates())
        else:
            yield route


def _dependency_calls(dependant: Any) -> Iterator[Callable[..., Any]]:
    for sub in dependant.dependencies:
        if sub.call is not None:
            yield sub.call
        yield from _dependency_calls(sub)


def _required_permissions(call: Callable[..., Any]) -> frozenset[str]:
    """Permissions enforced by a ``require(...)`` check, read from the check's closure.

    A check whose body no longer uses its permission set enforces nothing and reports an empty
    set, so the inventory test fails on that route (rather than the fixture erroring).
    """
    if getattr(call, "__qualname__", "") != "require.<locals>.check":
        return frozenset()
    needed = inspect.getclosurevars(call).nonlocals.get("needed")
    return frozenset(needed) if isinstance(needed, frozenset) else frozenset()


def served_routes(app: FastAPI) -> tuple[list[ServedRoute], set[str]]:
    """(API routes with their enforced dependencies, paths of non-API framework routes)."""
    api: list[ServedRoute] = []
    other: set[str] = set()
    for effective in _effective_routes(app.routes):
        original = getattr(effective, "original_route", effective)
        path = str(getattr(effective, "path", ""))
        if not isinstance(original, APIRoute):
            other.add(path)
            continue
        calls = list(_dependency_calls(original.dependant))
        permissions: frozenset[str] = frozenset()
        for call in calls:
            permissions |= _required_permissions(call)
        methods: set[str] = set(getattr(effective, "methods", None) or original.methods or ())
        for method in sorted(methods):
            api.append(
                ServedRoute(
                    method=method,
                    path=path,
                    authenticates=any(call is current_context for call in calls),
                    permissions=permissions,
                    dependency_names=tuple(getattr(c, "__qualname__", repr(c)) for c in calls),
                )
            )
    return api, other


# ------------------------------------------------------------------------- tenant tables


class TableKind(Enum):
    TENANT = "tenant"  # full RLS: rows of the bound organisation only, for every command
    CATALOGUE = "catalogue"  # roles: system rows (no org) + own org's rows; app role read-only
    # Insert and read own organisation, never change (audit_logs also takes pre-auth inserts;
    # ticket messages and events are immutable once written).
    APPEND_ONLY = "append_only"


@dataclass(frozen=True)
class Table:
    name: str
    kind: TableKind
    org_column: str = "organization_id"
    # Column that identifies one row (ticket_sequences is keyed by its organisation).
    key_column: str = "id"
    # A harmless column the app may legitimately update (for cross-org UPDATE probes).
    update_set: str | None = None
    # The app role must not have DELETE (soft delete / append-only).
    app_may_delete: bool = True


TABLES: tuple[Table, ...] = (
    Table("organizations", TableKind.TENANT, org_column="id", update_set="name = 'Hacked Ltd'",
          app_may_delete=False),
    Table("users", TableKind.TENANT, update_set="full_name = 'Hacked'", app_may_delete=False),
    Table("customers", TableKind.TENANT, update_set="full_name = 'Hacked'"),
    Table("auth_sessions", TableKind.TENANT, update_set="revoked_at = now()"),
    Table("invitations", TableKind.TENANT, update_set="expires_at = now() + interval '1 hour'"),
    Table("roles", TableKind.CATALOGUE, update_set="name = 'Hacked'", app_may_delete=False),
    Table("audit_logs", TableKind.APPEND_ONLY, app_may_delete=False),
    # P3-T2 (migration 0003, D-P3T2-5)
    Table("ticket_categories", TableKind.TENANT, update_set="name = 'Hacked'",
          app_may_delete=False),
    Table("ticket_sequences", TableKind.TENANT, key_column="organization_id",
          update_set="next_value = next_value + 1", app_may_delete=False),
    Table("tickets", TableKind.TENANT, update_set="subject = 'Hacked subject'",
          app_may_delete=False),
    Table("ticket_messages", TableKind.APPEND_ONLY, app_may_delete=False),
    Table("attachments", TableKind.TENANT, update_set="original_filename = 'hacked.txt'"),
    Table("ticket_events", TableKind.APPEND_ONLY, app_may_delete=False),
    Table("customer_feedback", TableKind.TENANT, update_set="comment = 'Hacked'",
          app_may_delete=False),
    Table("notifications", TableKind.TENANT, update_set="read_at = now()"),
    # P5-T8 (migration 0008): analysis runs, never changed once stored
    Table("ticket_ai_analyses", TableKind.APPEND_ONLY, app_may_delete=False),
    # P6-T1 (migration 0009): replaced when another embedder is active, never deleted.
    Table("ticket_embeddings", TableKind.TENANT, key_column="ticket_id",
          update_set="updated_at = now()", app_may_delete=False),
    # P6-T3 (migration 0010): agents' link decisions; a decision changes, a row is never deleted.
    Table("ticket_links", TableKind.TENANT, update_set="status = 'rejected'",
          app_may_delete=False),
    # P7-T1 (migration 0011): archived, never deleted.
    Table("knowledge_articles", TableKind.TENANT, update_set="title = 'Hacked'",
          app_may_delete=False),
    # P7-T2 (migration 0012): derived search chunks, replaced wholesale by the indexing job.
    Table("knowledge_chunks", TableKind.TENANT, update_set="content = 'Hacked'"),
    # P7-T5 (migration 0013): the audit of reply drafts; the decision changes, never deleted.
    Table("ai_response_suggestions", TableKind.TENANT, update_set="status = 'discarded'",
          app_may_delete=False),
    # P9-T1 (migration 0014): SLA policies; deactivated, never deleted.
    Table("sla_policies", TableKind.TENANT, update_set="name = 'Hacked'", app_may_delete=False),
    # P10 (migration 0016): metrics are derived and rebuilt (deletable); insights are not.
    Table("daily_ticket_metrics", TableKind.TENANT, key_column="category_id",
          update_set="tickets_created = 99"),
    Table("business_insights", TableKind.TENANT, update_set="status = 'dismissed'",
          app_may_delete=False),
    # P9-T3 (migration 0015): profiles are never deleted; a person's skills are replaced.
    Table("agent_profiles", TableKind.TENANT, key_column="user_id",
          update_set="max_open_tickets = 99", app_may_delete=False),
    Table("agent_skills", TableKind.TENANT, key_column="user_id", update_set="proficiency = 5"),
    # P11 (migration 0017): import jobs are never deleted; a new dry run replaces row issues.
    Table("import_jobs", TableKind.TENANT, update_set="original_filename = 'hacked.csv'",
          app_may_delete=False),
    Table("import_row_errors", TableKind.TENANT, update_set="row_number = 99"),
)  # fmt: skip

TABLES_BY_NAME = {table.name: table for table in TABLES}
assert len(TABLES_BY_NAME) == len(TABLES), "duplicate table declaration"

# ------------------------------------------------------------------- every other relation

# Every relation (table, partitioned table, view, materialized view, foreign table) in every
# non-system schema must be declared: in TABLES (tenant data, public schema), GLOBAL_TABLES
# (no organisation; with the reason) or VIEWS. Names are schema-qualified.
GLOBAL_TABLES: dict[str, str] = {
    "public.permissions": "global permission catalogue, read-only for the app",
    "public.role_permissions": "grants of roles; visibility follows roles (RLS), read-only",
    "public.alembic_version": "migration bookkeeping, read-only for the app",
    "public.ml_models": "platform model registry (P5-T7), read-only for the app",
}
# Views must be created WITH (security_invoker = true): an ordinary view runs with its owner's
# rights, and the owner has cross-organisation lookup policies (pre-auth resolvers), so a view
# would hand the app other organisations' rows. Declare each view here with what it is for.
VIEWS: dict[str, str] = {}
# Objects created and dropped by specific tests, never by migrations. Only these exact names
# are ignored; nothing is ignored because of a naming pattern.
PROBE_OBJECTS = frozenset(
    {
        "public._tenant_probe",  # tests/integration/conftest.py (probe_table fixture)
        "public._log_probe",  # tests/integration/test_sensitive_logging.py
    }
)


def declared_relations() -> set[str]:
    return {f"public.{name}" for name in TABLES_BY_NAME} | set(GLOBAL_TABLES) | set(VIEWS)
