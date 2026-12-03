"""Ticket search controls (P3-T4), each with a positive control.

Search only narrows a list the caller may already read, so it must never widen it:

* another organisation's tickets are never found, by words, typos or reference;
* a customer never finds another customer's tickets in the same organisation;
* message text (public replies and internal notes) is not searched, so a note's words find
  nothing, for customers and staff alike;
* customers cannot sort by the internal priority;
* hostile ``q``, ``sort`` and ``cursor`` values are a 4xx or a harmless search: never a 500,
  never extra rows (``q`` is always a bound parameter; mutant ``search_query_interpolated``).
"""

import secrets
import string
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.modules.auth.tokens import AccessTokenService
from tests.integration.security.world import API, Org, Principal, World, add_customer, expect

HOSTILE_Q = [
    "x') OR ('t",
    "x') OR true --",
    "'; DROP TABLE tickets; --",
    "zz' || (SELECT string_agg(subject, ' ') FROM tickets) || '",
    "%' OR '1'='1",
    "\\' OR 1=1 --",
    "x'::regconfig, 'y",
    ") OR 1=1 --",
    "!!& | <-> :* (()",
    "<%> @@ ~~ %%",
    "${jndi:ldap://x}",
    "%s %d {0} {q}",
    "Ω≈ç√∫ \U0001d4e4\U0001d4f7 مرحبا",  # non-Latin and astral characters
]
HOSTILE_SORT = ["created_at; DROP TABLE tickets", "-priority,id", "(SELECT 1)", "id", "-", "%00"]
HOSTILE_CURSOR = [
    "' OR 1=1 --",
    "00000000-0000-0000-0000-000000000000' OR '1'='1",
    "eyJzIjoiLXVwZGF0ZWRfYXQiLCJ2IjoiJyBPUiAxPTEgLS0iLCJpZCI6IngifQ",
    "e30",
    "../../etc/passwd",
]


def word() -> str:
    """A fresh lowercase word that no other ticket contains."""
    return "".join(secrets.choice(string.ascii_lowercase) for _ in range(14))


def open_ticket(client: TestClient, who: Principal, subject: str) -> uuid.UUID:
    body = expect(
        client.post(f"{API}/portal/tickets",
                    json={"subject": subject, "description": f"Details about {subject}."},
                    headers=who.headers),
        201,
    )  # fmt: skip
    return uuid.UUID(body["id"])


def found(client: TestClient, path: str, who: Principal, **params: Any) -> set[uuid.UUID]:
    body = expect(client.get(f"{API}{path}", params={"limit": 100, **params},
                             headers=who.headers), 200)  # fmt: skip
    return {uuid.UUID(item["id"]) for item in body["items"]}


def staff_found(client: TestClient, org: Org, **params: Any) -> set[uuid.UUID]:
    return found(client, "/tickets", org.agent, **params)


def reference_of(client: TestClient, org: Org, ticket_id: uuid.UUID) -> str:
    body = expect(client.get(f"{API}/tickets/{ticket_id}", headers=org.admin.headers), 200)
    return str(body["reference"])


def test_search_never_finds_another_organisations_tickets(client: TestClient, world: World) -> None:
    shared = word()
    mine = open_ticket(client, world.a.customer, f"{shared} invoice problem")
    theirs = open_ticket(client, world.b.customer, f"{shared} invoice problem")
    typo = shared[:5] + shared[6:]  # one letter dropped: a fuzzy subject match
    their_reference = reference_of(client, world.b, theirs)

    for q in (shared, typo, f'"{shared} invoice"'):
        assert staff_found(client, world.a, q=q) == {mine}, q  # positive control included
        assert found(client, "/portal/tickets", world.a.customer, q=q) == {mine}, q
        assert staff_found(client, world.b, q=q) == {theirs}, q
    # Their reference, in either case, finds none of their tickets here (whatever it finds is
    # one of ours: reference prefixes come from slugs and may coincide).
    ours = staff_found(client, world.a)
    for q in (their_reference, their_reference.lower()):
        assert staff_found(client, world.a, q=q) <= ours - {theirs}, q
        assert theirs not in found(client, "/portal/tickets", world.a.customer, q=q), q
    assert staff_found(client, world.b, q=their_reference) == {theirs}  # positive control


def test_a_customer_never_finds_another_customers_tickets(
    client: TestClient, tokens: AccessTokenService, world: World
) -> None:
    org = world.a
    other = add_customer(client, tokens, org)
    shared = word()
    mine = open_ticket(client, org.customer, f"{shared} delivery late")
    theirs = open_ticket(client, other, f"{shared} delivery late")
    their_reference = reference_of(client, org, theirs)

    for q in (shared, shared[:-1], their_reference, their_reference.lower()):
        assert theirs not in found(client, "/portal/tickets", org.customer, q=q), q
    assert found(client, "/portal/tickets", org.customer, q=shared) == {mine}  # positive control
    assert found(client, "/portal/tickets", other, q=shared) == {theirs}
    assert found(client, "/portal/tickets", other, q=their_reference) == {theirs}
    assert staff_found(client, org, q=shared) == {mine, theirs}  # staff see both


def test_message_text_and_internal_notes_are_not_searched(client: TestClient, world: World) -> None:
    org = world.a
    subject_word, note_word, reply_word, customer_word = word(), word(), word(), word()
    ticket_id = open_ticket(client, org.customer, f"{subject_word} account locked")
    expect(client.post(f"{API}/tickets/{ticket_id}/messages",
                       json={"body": f"VIP, {note_word}", "visibility": "internal"},
                       headers=org.agent.headers), 201)  # fmt: skip
    expect(client.post(f"{API}/tickets/{ticket_id}/messages", json={"body": reply_word},
                       headers=org.agent.headers), 201)  # fmt: skip
    expect(client.post(f"{API}/portal/tickets/{ticket_id}/messages",
                       json={"body": customer_word},
                       headers=org.customer.headers), 201)  # fmt: skip

    for q in (note_word, note_word[:-1], reply_word, customer_word):
        assert staff_found(client, org, q=q) == set(), q
        assert found(client, "/portal/tickets", org.customer, q=q) == set(), q
    # Positive control: the ticket's own subject is found by both.
    assert staff_found(client, org, q=subject_word) == {ticket_id}
    assert found(client, "/portal/tickets", org.customer, q=subject_word) == {ticket_id}


def test_customers_cannot_sort_by_priority(client: TestClient, world: World) -> None:
    org = world.a
    for sort in ("priority", "-priority"):
        refused = client.get(f"{API}/portal/tickets", params={"sort": sort},
                             headers=org.customer.headers)  # fmt: skip
        assert refused.status_code == 422, refused.text
        allowed = client.get(f"{API}/tickets", params={"sort": sort}, headers=org.agent.headers)
        assert allowed.status_code == 200, allowed.text  # positive control: staff may


@pytest.mark.parametrize("q", HOSTILE_Q)
def test_hostile_search_text_is_a_harmless_search(client: TestClient, world: World, q: str) -> None:
    """Never a 500, never a row that does not match: these words occur in no ticket."""
    org = world.a
    for path, who in (("/tickets", org.agent), ("/portal/tickets", org.customer)):
        response = client.get(f"{API}{path}", params={"q": q}, headers=who.headers)
        assert response.status_code == 200, (path, response.status_code, response.text)
        assert response.json()["items"] == [], (path, q)


@pytest.mark.parametrize(
    ("param", "value"),
    [("q", "nul\x00byte"), ("q", "x" * 201), ("q", " "), ("q", "\x1b[31m")]
    + [("sort", value) for value in HOSTILE_SORT]
    + [("cursor", value) for value in HOSTILE_CURSOR],
)
def test_hostile_parameters_are_refused_cleanly(
    client: TestClient, world: World, param: str, value: str
) -> None:
    org = world.a
    for path, who in (("/tickets", org.agent), ("/portal/tickets", org.customer)):
        for sort in ("-created_at", "-updated_at"):
            params = {"sort": sort, param: value}
            response = client.get(f"{API}{path}", params=params, headers=who.headers)
            assert response.status_code in (400, 422), (path, params, response.text)
            assert response.headers["content-type"].startswith("application/problem+json")
