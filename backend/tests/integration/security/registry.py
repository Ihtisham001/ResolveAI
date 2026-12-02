"""The security registry: every HTTP route and every tenant-owned table, declared once.

CI fails (D3, strict) when the application has a route or a tenant table that is not declared
here, when a declaration no longer exists, or when a route's real dependencies disagree with its
declared access level. Declaring a route is what enrols it in the permission matrix and the
cross-organisation tests, so a new module cannot skip them.

How to register a new module: see README.md in this directory.
"""

import inspect
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.routing import BaseRoute

from app.modules.auth.dependencies import current_context
from app.modules.auth.tokens import AccessTokenService
from tests.integration.security.world import API, Org, add_staff, invite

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
    # Accepts the shared ``cursor`` pagination parameter (keyset: items with id < cursor).
    paginated: bool = False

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
