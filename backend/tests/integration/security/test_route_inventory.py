"""Every route is declared, and its REAL dependencies enforce what the declaration says.

Registry membership alone proves nothing: these tests read each route's dependency tree and
check that ``current_context`` (token + session/user/pv check) and the exact ``require(...)``
permissions are present. test_route_matrix.py then proves the same by sending requests.
"""

import pytest
from fastapi import FastAPI

from app.main import create_app
from app.modules.auth.permissions import PERMISSIONS
from tests.auth_support import auth_settings
from tests.integration.security.registry import (
    EXPECTED_PERMISSIONS,
    FRAMEWORK_ROUTES,
    ROUTES,
    ROUTES_BY_KEY,
    Access,
    Route,
    ServedRoute,
    role_may_call,
    served_routes,
)


@pytest.fixture(scope="module")
def app() -> FastAPI:
    return create_app(auth_settings())


@pytest.fixture(scope="module")
def served(app: FastAPI) -> dict[tuple[str, str], ServedRoute]:
    api, _ = served_routes(app)
    return {(route.method, route.path): route for route in api}


def test_introspection_finds_exactly_the_openapi_operations(
    app: FastAPI, served: dict[tuple[str, str], ServedRoute]
) -> None:
    """Guards the introspection helper: if FastAPI internals change, this fails loudly."""
    documented = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }
    assert documented, "the OpenAPI schema lists no operations"
    assert set(served) == documented


def test_every_served_route_is_declared(served: dict[tuple[str, str], ServedRoute]) -> None:
    undeclared = sorted(set(served) - set(ROUTES_BY_KEY))
    assert not undeclared, (
        f"routes missing from tests/integration/security/registry.py: {undeclared}. "
        "Declare their access level (see README.md in that directory)."
    )


def test_every_declared_route_is_served(served: dict[tuple[str, str], ServedRoute]) -> None:
    stale = sorted(set(ROUTES_BY_KEY) - set(served))
    assert not stale, f"declared routes the app no longer serves: {stale}"


def test_only_known_framework_routes_exist_besides_the_api(app: FastAPI) -> None:
    _, other = served_routes(app)
    assert other <= FRAMEWORK_ROUTES, sorted(other - FRAMEWORK_ROUTES)


@pytest.mark.parametrize("route", ROUTES, ids=lambda r: f"{r.method} {r.path}")
def test_dependencies_enforce_the_declared_access(
    route: Route, served: dict[tuple[str, str], ServedRoute]
) -> None:
    actual = served[route.key]
    if route.access is Access.PUBLIC:
        assert not actual.authenticates and not actual.permissions, actual.dependency_names
    elif route.access is Access.AUTHENTICATED:
        assert actual.authenticates, f"{route.key} does not verify the access token"
        assert not actual.permissions, actual.permissions
    else:
        assert actual.authenticates, f"{route.key} does not verify the access token"
        assert route.permissions, f"{route.key} is PROTECTED but declares no permission"
        assert actual.permissions == route.permissions, (actual.permissions, route.permissions)


@pytest.mark.parametrize("route", ROUTES, ids=lambda r: f"{r.method} {r.path}")
def test_declarations_are_complete(route: Route) -> None:
    assert route.permissions <= PERMISSIONS, route.permissions - PERMISSIONS
    if route.access is Access.PUBLIC:
        assert route.prepare is None and route.resource is None
        return
    assert (route.prepare is None) != (route.resource is None), "exactly one request builder"
    if "{" in route.path:
        assert route.resource is not None, "a route with an id in its path needs a Resource"
    assert route.actor in EXPECTED_PERMISSIONS, route.actor
    assert role_may_call(route, route.actor), f"{route.key}: its actor may not call it"
    if route.binary:
        # A file: a download of one resource (P3-T5) or a report export (P8-T2). The file must
        # contain the declared own ids.
        assert route.method == "GET"
        assert route.own_ids is not None and not route.no_tenant_data and not route.paginated
    elif route.method == "GET" and route.resource is not None:
        # The positive control of a single-resource read is the resource's own id.
        assert route.own_ids is None and not route.no_tenant_data
    elif route.method == "GET":
        # The cross-organisation leak check needs a positive control (own ids that must appear)
        # or an explicit statement that the route returns no tenant data.
        assert (route.own_ids is None) == route.no_tenant_data, (
            f"{route.key}: declare own_ids or no_tenant_data=True"
        )
    else:
        assert route.own_ids is None and not route.no_tenant_data and not route.paginated
