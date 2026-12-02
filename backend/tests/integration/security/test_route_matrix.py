"""Every non-public route x every kind of caller, over HTTP against the real stack.

Expected outcomes come from the declaration (registry.py) and the caller's permissions as the
database grants them (``GET /auth/me``), so the matrix follows the seeded roles. That the seeded
roles equal SECURITY_DESIGN.md §3 is proven separately (test_permissions_and_tenant_context.py).
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.integration.security.assertions import (
    assert_allowed,
    assert_forbidden,
    assert_unauthenticated,
)
from tests.integration.security.registry import ROUTES, Access, Call, Ctx, Route
from tests.integration.security.world import API, ROLES, World

GUARDED = [route for route in ROUTES if route.access is not Access.PUBLIC]
ROUTE_IDS = [f"{route.method} {route.path}" for route in GUARDED]


def send(client: TestClient, call: Call, headers: dict[str, str]) -> Any:
    return client.request(call.method, call.path, json=call.json, headers=headers)


@pytest.fixture(scope="module")
def granted(client: TestClient, world: World) -> dict[str, frozenset[str]]:
    """Permissions each role really holds, as the API reports them."""
    result = {}
    for role in ROLES:
        me = client.get(f"{API}/auth/me", headers=world.a.principals[role].headers)
        assert me.status_code == 200, me.text
        result[role] = frozenset(me.json()["permissions"])
    return result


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
    route: Route, role: str, ctx_a: Ctx, granted: dict[str, frozenset[str]]
) -> None:
    response = send(ctx_a.client, route.build(ctx_a), ctx_a.org.principals[role].headers)
    if route.permissions <= granted[role]:
        assert_allowed(response, route.success)  # positive control
    else:
        assert_forbidden(response)


def test_the_matrix_has_both_allowed_and_denied_cells(
    granted: dict[str, frozenset[str]],
) -> None:
    """A matrix where every cell passes or every cell fails would prove nothing."""
    protected = [route for route in GUARDED if route.access is Access.PROTECTED]
    outcomes = {route.permissions <= granted[role] for route in protected for role in ROLES}
    assert outcomes == {True, False}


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
            method, path, json=call.json, headers=headers, follow_redirects=follow
        )
        if route.access is Access.AUTHENTICATED and role == "customer":
            continue  # customers may legitimately reach /auth/me through any spelling
        assert response.status_code not in range(200, 300), (method, path, response.status_code)
