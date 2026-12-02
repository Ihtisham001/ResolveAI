"""Organisation B against organisation A's resources, through every declared route.

* Every route that addresses a resource by id: B gets the same 404 as for an id that does not
  exist, and A's resource is unchanged afterwards. A's own admin succeeds (positive control).
* Every readable route: B's responses never contain any identifier of A, including when B puts
  A's identifiers into query parameters (pagination cursors) or the body.
"""

import uuid

import pytest

from tests.integration.security.assertions import (
    assert_allowed,
    assert_hidden_like_missing,
    assert_no_foreign_ids,
)
from tests.integration.security.registry import ROUTES, Access, Ctx, Route
from tests.integration.security.world import API, ROLES, World

BY_ID = [route for route in ROUTES if route.resource is not None]
READABLE = [
    route for route in ROUTES if route.access is not Access.PUBLIC and route.method == "GET"
]


def ids(routes: list[Route]) -> list[str]:
    return [f"{route.method} {route.path}" for route in routes]


@pytest.mark.parametrize("route", BY_ID, ids=ids(BY_ID))
def test_another_organisations_resource_is_indistinguishable_from_a_missing_one(
    route: Route, ctx_a: Ctx, ctx_b: Ctx
) -> None:
    assert route.resource is not None
    resource_id = route.resource.create(ctx_a)
    before = route.resource.snapshot(ctx_a, resource_id)
    assert before is not None, "the resource must exist in its own organisation"

    attempt = route.resource.call(resource_id)
    foreign = ctx_b.client.request(
        attempt.method, attempt.path, json=attempt.json, headers=ctx_b.org.admin.headers
    )
    missing_call = route.resource.call(uuid.uuid4())
    missing = ctx_b.client.request(
        missing_call.method, missing_call.path, json=missing_call.json,
        headers=ctx_b.org.admin.headers,
    )  # fmt: skip
    assert_hidden_like_missing(foreign, missing)
    assert route.resource.snapshot(ctx_a, resource_id) == before, "B changed A's resource"

    # Positive control: the same request by A's own admin works.
    own = ctx_a.client.request(
        attempt.method, attempt.path, json=attempt.json, headers=ctx_a.org.admin.headers
    )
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
                                              headers=headers))  # fmt: skip
    foreign, missing = responses
    assert foreign.status_code == missing.status_code
    assert foreign.status_code in (403, 404)


@pytest.mark.parametrize("route", READABLE, ids=ids(READABLE))
@pytest.mark.parametrize("role", ROLES)
def test_read_responses_never_contain_another_organisations_ids(
    route: Route, role: str, ctx_b: Ctx, world: World
) -> None:
    call = route.build(ctx_b)
    response = ctx_b.client.get(call.path, headers=world.b.principals[role].headers)
    if response.status_code == 200:
        assert_no_foreign_ids(response.json(), world.a.known_ids)


@pytest.mark.parametrize("route", READABLE, ids=ids(READABLE))
def test_foreign_ids_in_query_parameters_reveal_nothing(
    route: Route, ctx_b: Ctx, world: World
) -> None:
    call = route.build(ctx_b)
    for foreign_id in sorted(world.a.known_ids, key=str):
        response = ctx_b.client.get(
            call.path,
            params={"cursor": str(foreign_id), "organization_id": str(foreign_id)},
            headers=world.b.admin.headers,
        )
        assert response.status_code in (200, 400, 422), response.text
        assert_no_foreign_ids(response.json(), world.a.known_ids)


def test_own_reads_do_contain_own_ids(ctx_a: Ctx, world: World) -> None:
    """Positive control for the leak detector: A's admin sees A's agent and invitations."""
    users = ctx_a.client.get(f"{API}/users", headers=world.a.admin.headers).json()
    invitations = ctx_a.client.get(f"{API}/invitations", headers=world.a.admin.headers).json()
    listed = {item["id"] for item in users["items"] + invitations["items"]}
    assert str(world.a.agent.user_id) in listed
    assert len(listed & {str(value) for value in world.a.known_ids}) >= 2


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
