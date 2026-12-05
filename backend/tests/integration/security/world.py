"""Two organisations, A and B, built only through the public HTTP API.

Every organisation has an admin (signup), an agent (invitation + acceptance) and a customer
(self-registration), each holding a real access token issued by the real auth service. Nothing is
inserted behind the API's back, so a world is exactly what production would contain.

Slugs and emails carry random suffixes, so worlds never collide and tests are independent of
execution order and of data left by earlier runs.
"""

import secrets
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx2 as httpx
from fastapi.testclient import TestClient

from app.modules.auth.tokens import AccessTokenService

PASSWORD = "violet kangaroo eats 7 lemons"
API = "/api/v1"
ROLES = ("admin", "agent", "customer")


@dataclass(frozen=True)
class Principal:
    """One authenticated user: identifiers plus the Authorization header of a live token."""

    role: str
    email: str
    user_id: uuid.UUID
    organization_id: uuid.UUID
    session_id: uuid.UUID
    headers: dict[str, str]


@dataclass
class Org:
    label: str
    slug: str
    id: uuid.UUID
    principals: dict[str, Principal]
    pending_invitation_id: uuid.UUID | None = None
    # P3-T3: two tickets of the organisation's customer and the organisation's categories.
    ticket_ids: list[uuid.UUID] = field(default_factory=list)
    category_ids: set[uuid.UUID] = field(default_factory=set)
    # P4-T4: each staff role's notification ids (harness world only, see build_world).
    notification_ids: dict[str, set[uuid.UUID]] = field(default_factory=dict)
    # Every identifier of this organisation that the API has handed out (users, invitations,
    # sessions, the organisation itself). Used to prove another organisation never sees one.
    known_ids: set[uuid.UUID] = field(default_factory=set)

    @property
    def admin(self) -> Principal:
        return self.principals["admin"]

    @property
    def agent(self) -> Principal:
        return self.principals["agent"]

    @property
    def customer(self) -> Principal:
        return self.principals["customer"]


@dataclass(frozen=True)
class World:
    a: Org
    b: Org


def expect(response: httpx.Response, *statuses: int) -> dict[str, Any]:
    assert response.status_code in statuses, (response.status_code, response.text)
    body: dict[str, Any] = response.json() if response.content else {}
    return body


def principal_from(
    tokens: AccessTokenService, role: str, email: str, body: dict[str, Any]
) -> Principal:
    """Build a Principal from a token response, verifying the token with the real verifier."""
    claims = tokens.verify(body["access_token"])
    assert claims.role == role
    return Principal(
        role=role,
        email=email,
        user_id=claims.user_id,
        organization_id=claims.organization_id,
        session_id=claims.session_id,
        headers={"Authorization": f"Bearer {body['access_token']}"},
    )


def signup(client: TestClient, tokens: AccessTokenService, label: str) -> Org:
    slug = f"sec-{label}-{secrets.token_hex(5)}"
    email = f"admin@{slug}.test"
    body = expect(
        client.post(
            f"{API}/auth/organizations",
            json={
                "organization_name": f"Security {label.upper()} Ltd",
                "organization_slug": slug,
                "full_name": "Ada Admin",
                "email": email,
                "password": PASSWORD,
            },
        ),
        201,
    )
    admin = principal_from(tokens, "admin", email, body)
    org = Org(label, slug, uuid.UUID(body["organization_id"]), {"admin": admin})
    org.known_ids |= {org.id, admin.user_id, admin.session_id}
    return org


def invite(client: TestClient, org: Org, role: str = "agent") -> tuple[uuid.UUID, str, str]:
    """Create an invitation as the org admin. Returns (invitation id, email, raw token)."""
    email = f"staff-{secrets.token_hex(4)}@example.test"
    body = expect(
        client.post(
            f"{API}/invitations", json={"email": email, "role": role}, headers=org.admin.headers
        ),
        201,
    )
    fragment = urlsplit(str(body["accept_url"])).fragment
    assert fragment.startswith("token=")
    invitation_id = uuid.UUID(body["id"])
    org.known_ids.add(invitation_id)
    return invitation_id, email, fragment.removeprefix("token=")


def add_staff(
    client: TestClient, tokens: AccessTokenService, org: Org, role: str = "agent"
) -> Principal:
    _, email, token = invite(client, org, role)
    body = expect(
        client.post(
            f"{API}/auth/invitations/accept",
            json={"token": token, "password": PASSWORD, "full_name": "Sam Staff"},
        ),
        201,
    )
    staff = principal_from(tokens, role, email, body)
    org.known_ids |= {staff.user_id, staff.session_id}
    return staff


def add_customer(client: TestClient, tokens: AccessTokenService, org: Org) -> Principal:
    email = f"customer-{secrets.token_hex(4)}@example.test"
    body = expect(
        client.post(
            f"{API}/auth/register",
            json={
                "org_slug": org.slug,
                "email": email,
                "password": PASSWORD,
                "full_name": "Cara Customer",
            },
        ),
        201,
    )
    customer = principal_from(tokens, "customer", email, body)
    org.known_ids |= {customer.user_id, customer.session_id}
    return customer


def create_ticket(client: TestClient, org: Org, customer: Principal | None = None) -> uuid.UUID:
    """A portal ticket of ``customer`` (default: the organisation's customer)."""
    body = expect(
        client.post(
            f"{API}/portal/tickets",
            json={
                "subject": "Payment fails at checkout",
                "description": "The card is declined although the bank shows no attempt.",
            },
            headers=(customer or org.customer).headers,
        ),
        201,
    )
    ticket_id = uuid.UUID(body["id"])
    org.known_ids.add(ticket_id)
    return ticket_id


def build_org(client: TestClient, tokens: AccessTokenService, label: str) -> Org:
    org = signup(client, tokens, label)
    org.principals["agent"] = add_staff(client, tokens, org, "agent")
    org.principals["customer"] = add_customer(client, tokens, org)
    # One pending invitation, so invitation lists are never empty.
    org.pending_invitation_id, _, _ = invite(client, org)
    # Two tickets, so ticket lists have something to page through (P3-T3).
    org.ticket_ids = [create_ticket(client, org), create_ticket(client, org)]
    categories = client.get(f"{API}/ticket-categories", headers=org.admin.headers)
    assert categories.status_code == 200, categories.text
    org.category_ids = {uuid.UUID(category["id"]) for category in categories.json()}
    org.known_ids |= org.category_ids
    return org


def add_notifications(client: TestClient, org: Org) -> None:
    """Two notifications for each staff role (P4-T4), so the list has a page to cursor through:
    on two more tickets, the admin assigns the agent (ticket_assigned) and the agent escalates
    (ticket_escalated, to the admin)."""
    for _ in range(2):
        ticket_id = create_ticket(client, org)
        for who, path, body, version in (
            (org.admin, "assign", {"assignee_id": str(org.agent.user_id)}, 1),
            (org.agent, "escalate", {"reason": "Harness escalation"}, 2),
        ):
            response = client.post(
                f"{API}/tickets/{ticket_id}/{path}",
                json=body,
                headers={**who.headers, "If-Match": f'"{version}"'},
            )
            assert response.status_code == 200, response.text
    # Picked by type, so this setup does not rely on the per-user filter that
    # test_notification_access.py (and its mutant) is about.
    for role, kind in (("admin", "ticket_escalated"), ("agent", "ticket_assigned")):
        response = client.get(f"{API}/notifications", headers=org.principals[role].headers)
        assert response.status_code == 200, response.text
        ids = {uuid.UUID(item["id"]) for item in response.json()["items"] if item["type"] == kind}
        assert len(ids) == 2, response.text
        org.notification_ids[role] = ids
        org.known_ids |= ids


def build_world(client: TestClient, tokens: AccessTokenService) -> World:
    world = World(a=build_org(client, tokens, "a"), b=build_org(client, tokens, "b"))
    for org in (world.a, world.b):
        add_notifications(client, org)
    return world
