"""Ticket controls the generic registry cannot express (P3-T3).

The registry proves organisation isolation and the role matrix of every ticket route. Inside one
organisation the ticket module adds its own controls, each with a mutant in mutants/:

* a customer reaches only their own tickets: another customer's ticket is indistinguishable
  from a missing one on every portal route, and is not changed by the attempt;
* internal notes never reach a customer, through any portal route;
* a staff change based on an old version is refused (optimistic locking);
* only ``tickets.assign.any`` may assign a ticket to someone else;
* a customer rates only their own tickets (P3-T6 feedback is one of the portal calls above).
"""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.modules.auth.tokens import AccessTokenService
from tests.integration.security.assertions import assert_hidden_like_missing, foreign_ids_in
from tests.integration.security.world import API, Org, World, add_customer, create_ticket, expect

PORTAL_CALLS = [
    ("GET", "", None),
    ("GET", "/messages", None),
    ("POST", "/messages", {"body": "Let me in"}),
    ("POST", "/reopen", {"message": "Reopen it"}),
    ("POST", "/close", None),
    ("POST", "/feedback", {"rating": 5, "comment": "Great"}),
]


def staff_view(client: TestClient, org: Org, ticket_id: uuid.UUID) -> dict[str, Any]:
    return expect(client.get(f"{API}/tickets/{ticket_id}", headers=org.admin.headers), 200)


def resolve(client: TestClient, org: Org, ticket_id: uuid.UUID) -> None:
    version = staff_view(client, org, ticket_id)["version"]
    for target in ("in_progress", "resolved"):
        expect(
            client.post(f"{API}/tickets/{ticket_id}/status", json={"status": target},
                        headers={**org.admin.headers, "If-Match": f'"{version}"'}),
            200,
        )  # fmt: skip
        version += 1


@pytest.mark.parametrize(
    ("method", "path", "body"), PORTAL_CALLS, ids=[c[0] + c[1] for c in PORTAL_CALLS]
)
def test_another_customers_ticket_is_indistinguishable_from_a_missing_one(
    client: TestClient,
    tokens: AccessTokenService,
    world: World,
    method: str,
    path: str,
    body: dict[str, str] | None,
) -> None:
    org = world.a
    owners_ticket = create_ticket(client, org)  # belongs to org.customer
    if path in ("/reopen", "/close", "/feedback"):
        resolve(client, org, owners_ticket)  # so the owner's own call can succeed
    before = staff_view(client, org, owners_ticket)
    intruder = add_customer(client, tokens, org)  # same organisation, different customer

    foreign = client.request(method, f"{API}/portal/tickets/{owners_ticket}{path}", json=body,
                             headers=intruder.headers)  # fmt: skip
    missing = client.request(method, f"{API}/portal/tickets/{uuid.uuid4()}{path}", json=body,
                             headers=intruder.headers)  # fmt: skip
    assert_hidden_like_missing(foreign, missing)
    assert staff_view(client, org, owners_ticket) == before, "the intruder changed the ticket"
    thread = client.get(f"{API}/tickets/{owners_ticket}/messages", headers=org.admin.headers)
    assert len(thread.json()["items"]) == 1, "the intruder added a message"
    owners_view = client.get(f"{API}/portal/tickets/{owners_ticket}", headers=org.customer.headers)
    assert owners_view.json()["feedback"] is None, "the intruder rated the ticket"

    # Positive control: the owner gets through.
    own = client.request(method, f"{API}/portal/tickets/{owners_ticket}{path}", json=body,
                         headers=org.customer.headers)  # fmt: skip
    assert own.status_code in (200, 201), own.text


def test_a_customers_list_holds_only_their_own_tickets(
    client: TestClient, tokens: AccessTokenService, world: World
) -> None:
    org = world.a
    other = add_customer(client, tokens, org)
    theirs = {create_ticket(client, org, other), create_ticket(client, org, other)}
    listed = expect(
        client.get(f"{API}/portal/tickets", params={"limit": "100"}, headers=org.customer.headers),
        200,
    )
    assert not foreign_ids_in(listed, theirs), "another customer's tickets are listed"
    assert foreign_ids_in(listed, set(org.ticket_ids)) == set(org.ticket_ids)  # positive control
    others = expect(
        client.get(f"{API}/portal/tickets", params={"limit": "100"}, headers=other.headers), 200
    )
    assert {uuid.UUID(item["id"]) for item in others["items"]} == theirs


def test_internal_notes_never_reach_a_customer(client: TestClient, world: World) -> None:
    org = world.a
    ticket_id = create_ticket(client, org)
    secret = f"internal-{uuid.uuid4().hex}"
    note = expect(
        client.post(f"{API}/tickets/{ticket_id}/messages",
                    json={"body": secret, "visibility": "internal"}, headers=org.agent.headers),
        201,
    )  # fmt: skip
    reply = expect(
        client.post(f"{API}/tickets/{ticket_id}/messages", json={"body": "We are on it."},
                    headers=org.agent.headers),
        201,
    )  # fmt: skip

    responses = [
        client.get(f"{API}/portal/tickets/{ticket_id}/messages", headers=org.customer.headers),
        client.get(f"{API}/portal/tickets/{ticket_id}", headers=org.customer.headers),
        client.get(f"{API}/portal/tickets", headers=org.customer.headers),
    ]
    for response in responses:
        assert response.status_code == 200, response.text
        assert secret not in response.text
        assert note["id"] not in response.text
        assert "internal" not in response.text
    thread = responses[0].json()["items"]
    assert [m["id"] for m in thread][1:] == [reply["id"]]  # positive control: public reply shown

    # Staff do see the note, and customers cannot write one.
    staff_thread = client.get(f"{API}/tickets/{ticket_id}/messages", headers=org.agent.headers)
    assert note["id"] in staff_thread.text
    attempt = client.post(
        f"{API}/portal/tickets/{ticket_id}/messages",
        json={"body": "sneaky", "visibility": "internal"}, headers=org.customer.headers,
    )  # fmt: skip
    assert attempt.status_code == 422


def test_a_change_based_on_an_old_version_is_refused(client: TestClient, world: World) -> None:
    org = world.a
    ticket_id = create_ticket(client, org)
    headers = {**org.agent.headers, "If-Match": '"1"'}
    first = client.patch(f"{API}/tickets/{ticket_id}", json={"priority": "high"}, headers=headers)
    assert first.status_code == 200, first.text
    stale = client.patch(f"{API}/tickets/{ticket_id}", json={"priority": "low"}, headers=headers)
    assert stale.status_code == 409, stale.text
    after = staff_view(client, org, ticket_id)
    assert (after["priority"], after["version"]) == ("high", 2)


def test_only_assign_any_may_assign_someone_else(client: TestClient, world: World) -> None:
    org = world.a
    ticket_id = create_ticket(client, org)
    path = f"{API}/tickets/{ticket_id}/assign"
    headers = {"If-Match": '"1"'}
    denied = client.post(path, json={"assignee_id": str(org.admin.user_id)},
                         headers={**org.agent.headers, **headers})  # fmt: skip
    assert denied.status_code == 403, denied.text
    assert staff_view(client, org, ticket_id)["assignee"] is None
    # Positive controls: the agent may take it, and the admin may give it to someone else.
    allowed = client.post(
        path, json={"assignee_id": "me"}, headers={**org.agent.headers, **headers}
    )
    assert allowed.status_code == 200, allowed.text
    reassigned = client.post(path, json={"assignee_id": str(org.admin.user_id)},
                             headers={**org.admin.headers, "If-Match": '"2"'})  # fmt: skip
    assert reassigned.status_code == 200, reassigned.text
