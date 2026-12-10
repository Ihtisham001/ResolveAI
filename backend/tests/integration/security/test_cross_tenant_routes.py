"""Organisation B against organisation A's resources, through every declared route.

* Every route that addresses a resource by id: B gets the same 404 as for an id that does not
  exist, and A's resource is unchanged afterwards. A's own admin succeeds (positive control).
* Every readable route: B's responses never contain any identifier of A, and do contain the
  identifiers of B's own data that the route is declared to return (positive control: the
  response really carries tenant data, so "no foreign id" is not vacuous). File downloads
  (``binary`` routes) are checked on the file's text.
* Routes are called by their declared ``actor`` (the admin, or the customer on portal routes).
* A's identifiers as pagination cursors are accepted (200, not a validation error) and applied
  (proven with an own cursor first), and still reveal nothing. An ``organization_id`` query
  parameter changes nothing. An ``organization_id`` in the body is rejected.
"""

import uuid
from urllib.parse import parse_qsl

import pytest

from tests.integration.security.assertions import (
    assert_allowed,
    assert_hidden_like_missing,
    assert_no_foreign_ids,
    foreign_ids_in,
)
from tests.integration.security.registry import ROUTES, Access, Ctx, Route, role_may_call
from tests.integration.security.world import API, ROLES, World

BY_ID = [route for route in ROUTES if route.resource is not None]
READABLE = [
    route for route in ROUTES if route.access is not Access.PUBLIC and route.method == "GET"
]
PAGINATED = [route for route in READABLE if route.paginated]
PAGE = {"limit": "100"}  # larger than any list in the test world: one page is everything


def ids(routes: list[Route]) -> list[str]:
    return [f"{route.method} {route.path}" for route in routes]


def body_of(route: Route, response: object) -> object:
    """What the leak checks search: the JSON document, or a file's text (binary routes)."""
    return response.text if route.binary else response.json()  # type: ignore[attr-defined]


@pytest.mark.parametrize("route", BY_ID, ids=ids(BY_ID))
def test_another_organisations_resource_is_indistinguishable_from_a_missing_one(
    route: Route, ctx_a: Ctx, ctx_b: Ctx
) -> None:
    assert route.resource is not None
    resource_id = route.resource.create(ctx_a)
    before = route.resource.snapshot(ctx_a, resource_id)
    assert before is not None, "the resource must exist in its own organisation"

    attempt = route.resource.call(resource_id)
    foreign_actor = ctx_b.org.principals[route.actor].headers
    foreign = ctx_b.client.request(
        attempt.method,
        attempt.path,
        json=attempt.json,
        content=attempt.content,
        headers=attempt.with_auth(foreign_actor),
    )
    missing_call = route.resource.call(uuid.uuid4())
    missing = ctx_b.client.request(
        missing_call.method, missing_call.path, json=missing_call.json,
        content=missing_call.content, headers=missing_call.with_auth(foreign_actor),
    )  # fmt: skip
    assert_hidden_like_missing(foreign, missing)
    assert route.resource.snapshot(ctx_a, resource_id) == before, "B changed A's resource"

    # Positive control: the same request by A's own actor (admin, or customer on portal routes).
    own = ctx_a.client.request(
        attempt.method, attempt.path, json=attempt.json, content=attempt.content,
        headers=attempt.with_auth(ctx_a.org.principals[route.actor].headers),
    )  # fmt: skip
    assert_allowed(own, route.success)


@pytest.mark.parametrize("route", BY_ID, ids=ids(BY_ID))
@pytest.mark.parametrize("role", ["agent", "customer"])
def test_lower_roles_of_another_organisation_learn_nothing_either(
    route: Route, role: str, ctx_a: Ctx, ctx_b: Ctx
) -> None:
    """Denied before lookup: the same answer for A's id as for a random id."""
    assert route.resource is not None
    resource_id = route.resource.create(ctx_a)
    headers = ctx_b.org.principals[role].headers
    responses = []
    for target in (resource_id, uuid.uuid4()):
        call = route.resource.call(target)
        responses.append(ctx_b.client.request(call.method, call.path, json=call.json,
                                              content=call.content,
                                              headers=call.with_auth(headers)))  # fmt: skip
    foreign, missing = responses
    assert foreign.status_code == missing.status_code
    assert foreign.status_code in (403, 404)


@pytest.mark.parametrize("route", READABLE, ids=ids(READABLE))
@pytest.mark.parametrize("role", ROLES)
def test_read_responses_carry_own_data_and_never_another_organisations_ids(
    route: Route, role: str, ctx_a: Ctx, ctx_b: Ctx, world: World
) -> None:
    if route.resource is not None:
        # One resource: its own id is the data the response must carry (a file instead carries
        # what its route declares in own_ids).
        resource_id = route.resource.create(ctx_b)
        call = route.resource.call(resource_id)
        own = route.own_ids(world.b, role) if route.own_ids is not None else {resource_id}
    else:
        call = route.build(ctx_b)
        own = route.own_ids(world.b, role) if route.own_ids is not None else set()
    response = ctx_b.client.get(call.path, headers=world.b.principals[role].headers)
    if not role_may_call(route, role):
        assert response.status_code == 403, response.text  # covered by the matrix too
        return
    assert response.status_code == 200, response.text
    body = body_of(route, response)
    assert_no_foreign_ids(body, world.a.known_ids)
    if route.no_tenant_data:
        return
    # Positive control.
    assert own, f"{route.key}: own_ids returned nothing to look for"
    assert foreign_ids_in(body, own) == own, "the response does not carry B's own data"
    # Symmetric control: the detector does fire on A's own response for the same route.
    call_a = route.resource.call(route.resource.create(ctx_a)) if route.resource else call
    own_a = body_of(route, ctx_a.client.get(call_a.path, headers=world.a.principals[role].headers))
    assert foreign_ids_in(own_a, world.a.known_ids)


def list_ids(response: object) -> list[str]:
    assert getattr(response, "status_code", None) == 200, getattr(response, "text", response)
    return [item["id"] for item in response.json()["items"]]  # type: ignore[attr-defined]


@pytest.mark.parametrize("route", PAGINATED, ids=ids(PAGINATED))
def test_foreign_cursors_are_applied_but_reveal_nothing(
    route: Route, ctx_b: Ctx, world: World
) -> None:
    call = route.build(ctx_b)
    headers = world.b.principals[route.actor].headers
    full = list_ids(ctx_b.client.get(call.path, params=PAGE, headers=headers))
    assert len(full) >= 2, "need at least two own items to prove the cursor is applied"

    # Positive control: an own cursor really changes the page (keyset: ids below the cursor).
    after_first = list_ids(
        ctx_b.client.get(call.path, params={**PAGE, "cursor": full[0]}, headers=headers)
    )
    assert after_first == full[1:]

    for foreign_id in sorted(world.a.known_ids, key=str):
        response = ctx_b.client.get(
            call.path, params={**PAGE, "cursor": str(foreign_id)}, headers=headers
        )
        assert response.status_code == 200, response.text  # accepted, not a validation error
        page = list_ids(response)
        assert set(page) <= set(full), "a foreign cursor returned rows B cannot otherwise see"
        assert_no_foreign_ids(response.json(), world.a.known_ids)


@pytest.mark.parametrize("route", READABLE, ids=ids(READABLE))
def test_an_organisation_id_query_parameter_changes_nothing(
    route: Route, ctx_b: Ctx, world: World
) -> None:
    call = route.build(ctx_b)
    headers = world.b.principals[route.actor].headers
    # Keep the route's own query (e.g. /kb/search?q=...): params= would replace it.
    path, _, query = call.path.partition("?")
    own = {**dict(parse_qsl(query)), **(PAGE if route.paginated else {})}
    baseline = ctx_b.client.get(path, params=own, headers=headers)
    assert baseline.status_code == 200, baseline.text
    for value in (str(world.a.id), str(uuid.uuid4())):
        params = {**own, "organization_id": value}
        response = ctx_b.client.get(path, params=params, headers=headers)
        assert response.status_code == 200, response.text
        assert body_of(route, response) == body_of(route, baseline)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/invitations", {"email": "x@example.test", "role": "agent"}),
        ("PATCH", "/users/{agent}", {"status": "disabled"}),
    ],
    ids=["create-invitation", "update-user"],
)
def test_an_organisation_id_in_the_body_is_rejected(
    method: str, path: str, body: dict[str, str], ctx_a: Ctx, ctx_b: Ctx, world: World
) -> None:
    """The tenant comes from the token only; naming one in the body is a validation error."""
    target = path.format(agent=world.b.agent.user_id)
    before = ctx_a.client.get(f"{API}/invitations", headers=world.a.admin.headers).json()
    response = ctx_b.client.request(
        method,
        f"{API}{target}",
        json={**body, "organization_id": str(world.a.id)},
        headers=world.b.admin.headers,
    )
    assert response.status_code == 422, response.text
    after = ctx_a.client.get(f"{API}/invitations", headers=world.a.admin.headers).json()
    assert after == before
    me = ctx_b.client.get(f"{API}/auth/me", headers=world.b.agent.headers)
    assert me.status_code == 200  # B's agent was not disabled either
