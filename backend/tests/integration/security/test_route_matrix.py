"""Every non-public route x every kind of caller, over HTTP against the real stack.

Expected outcomes come from the declaration (registry.py) and EXPECTED_PERMISSIONS, the role
matrix of SECURITY_DESIGN.md §3 written out in the harness. Nothing is derived from what the
application or the database say about themselves, so a seed or code change that gives a role
more than the design allows fails here (and in the escalation mutant).
"""

from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from tests.integration.conftest import StackUrls, libpq_dsn
from tests.integration.identity import as_owner
from tests.integration.security.assertions import (
    assert_allowed,
    assert_forbidden,
    assert_unauthenticated,
)
from tests.integration.security.registry import (
    EXPECTED_PERMISSIONS,
    ROUTES,
    Access,
    Call,
    Ctx,
    Route,
    role_may_call,
)
from tests.integration.security.world import API, ROLES, World

GUARDED = [route for route in ROUTES if route.access is not Access.PUBLIC]
ROUTE_IDS = [f"{route.method} {route.path}" for route in GUARDED]


def send(client: TestClient, call: Call, headers: dict[str, str]) -> Any:
    return client.request(
        call.method,
        call.path,
        json=call.json,
        content=call.content,
        headers=call.with_auth(headers),
    )


def system_role_grants(conn: psycopg.Connection) -> dict[str, frozenset[str]]:
    """Permission keys of each system role, as stored in the database."""
    rows = conn.execute(
        "SELECT r.key, p.key FROM roles r JOIN role_permissions rp ON rp.role_id = r.id "
        "JOIN permissions p ON p.id = rp.permission_id WHERE r.organization_id IS NULL"
    ).fetchall()
    grants: dict[str, set[str]] = {}
    for role, permission in rows:
        grants.setdefault(role, set()).add(permission)
    return {role: frozenset(keys) for role, keys in grants.items()}


def grant_mismatches(grants: dict[str, frozenset[str]]) -> dict[str, dict[str, list[str]]]:
    """Roles whose grants differ from the design: {role: {"extra": [...], "missing": [...]}}."""
    mismatches = {}
    for role in sorted(set(grants) | set(EXPECTED_PERMISSIONS)):
        actual = grants.get(role, frozenset())
        expected = EXPECTED_PERMISSIONS.get(role, frozenset())
        if actual != expected:
            mismatches[role] = {
                "extra": sorted(actual - expected),
                "missing": sorted(expected - actual),
            }
    return mismatches


# --------------------------------------------------------------- role grants vs the design


def test_seeded_system_roles_match_the_design(urls: StackUrls, migrated: None) -> None:
    with as_owner(urls) as conn:
        assert grant_mismatches(system_role_grants(conn)) == {}


@pytest.mark.parametrize(
    ("role", "permission"),
    [("customer", "users.manage"), ("agent", "users.manage"), ("customer", "tickets.read.all")],
)
def test_an_escalated_grant_is_detected(
    role: str, permission: str, urls: StackUrls, migrated: None
) -> None:
    """Regression: a seed that gives a low-privilege role a restricted permission is caught.

    The owner inserts the grant inside a transaction that is always rolled back.
    """
    with psycopg.connect(libpq_dsn(urls.owner_db)) as conn:
        try:
            inserted = conn.execute(
                "INSERT INTO role_permissions (role_id, permission_id) "
                "SELECT r.id, p.id FROM roles r, permissions p "
                "WHERE r.key = %s AND r.organization_id IS NULL AND p.key = %s",
                (role, permission),
            ).rowcount
            mismatches = grant_mismatches(system_role_grants(conn))
        finally:
            conn.rollback()
    assert inserted == 1
    assert mismatches == {role: {"extra": [permission], "missing": []}}


@pytest.mark.parametrize("org_label", ["a", "b"])
@pytest.mark.parametrize("role", ROLES)
def test_each_principal_holds_exactly_the_designed_permissions(
    role: str, org_label: str, client: TestClient, world: World
) -> None:
    org = world.a if org_label == "a" else world.b
    me = client.get(f"{API}/auth/me", headers=org.principals[role].headers)
    assert me.status_code == 200, me.text
    assert frozenset(me.json()["permissions"]) == EXPECTED_PERMISSIONS[role]


# -------------------------------------------------------------------------- route matrix


@pytest.mark.parametrize("route", GUARDED, ids=ROUTE_IDS)
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer not-a-token"},
        {"Authorization": "Basic YWRtaW46YWRtaW4="},
    ],
    ids=["no-header", "empty-bearer", "garbage-token", "basic-auth"],
)
def test_unauthenticated_callers_get_401(route: Route, headers: dict[str, str], ctx_a: Ctx) -> None:
    assert_unauthenticated(send(ctx_a.client, route.build(ctx_a), headers))


@pytest.mark.parametrize("route", GUARDED, ids=ROUTE_IDS)
@pytest.mark.parametrize("role", ROLES)
def test_each_role_gets_exactly_what_its_permissions_allow(
    route: Route, role: str, ctx_a: Ctx
) -> None:
    response = send(ctx_a.client, route.build(ctx_a), ctx_a.org.principals[role].headers)
    if role_may_call(route, role):
        assert_allowed(response, route.success)  # positive control
    else:
        assert_forbidden(response)


def test_the_matrix_has_both_allowed_and_denied_cells() -> None:
    """A matrix where every cell passes or every cell fails would prove nothing."""
    protected = [route for route in GUARDED if route.access is Access.PROTECTED]
    for role in ("customer", "agent"):  # both low-privilege roles are denied somewhere
        assert any(not role_may_call(route, role) for route in protected), role
    # Admins may call every staff route; customer-only portal routes have their own actor.
    assert all(role_may_call(route, "admin") for route in protected if route.actor == "admin")
    assert all(role_may_call(route, route.actor) for route in protected)


def _variants(path: str) -> list[str]:
    return [
        f"{path}/",
        path.replace("/api/v1/", "/api/v1//"),
        path.upper(),
        path.replace("/api/v1/", "/api/V1/"),
        path.replace("/api/v1/", "/api/v1/./"),
        path.replace("/api/v1/", "/api/v1/auth/../"),
        path.replace("/api/v1/", "/api/v2/"),
        path.removeprefix("/api/v1"),
    ]


@pytest.mark.parametrize("route", GUARDED, ids=ROUTE_IDS)
@pytest.mark.parametrize("role", ["anonymous", "customer"])
@pytest.mark.parametrize("follow", [False, True], ids=["no-redirects", "follow-redirects"])
def test_alternative_spellings_of_a_route_never_bypass_it(
    route: Route, role: str, follow: bool, ctx_a: Ctx
) -> None:
    """Trailing slashes, case, dot segments, other prefixes and other methods never succeed."""
    call = route.build(ctx_a)
    headers = {} if role == "anonymous" else ctx_a.org.principals[role].headers
    attempts = [(call.method, variant) for variant in _variants(call.path)]
    attempts += [(method, call.path) for method in ("HEAD", "OPTIONS", "PUT", "TRACE")]
    for method, path in attempts:
        response = ctx_a.client.request(
            method,
            path,
            json=call.json,
            content=call.content,
            headers=call.with_auth(headers),
            follow_redirects=follow,
        )
        if role == "customer" and role_may_call(route, role):
            # Customers may legitimately reach routes they are allowed to call (/auth/me, their
            # portal routes) through spellings the HTTP client normalises (dot segments).
            continue
        assert response.status_code not in range(200, 300), (method, path, response.status_code)
