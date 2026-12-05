"""P4-T3b customer profile for staff (FR-2.12) over HTTP against the real database.

Cross-organisation isolation and the permission matrix of ``GET /customers/{id}`` are covered by
the security harness (registry.py); these tests pin the figures and the shape.
"""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.modules.auth.tokens import AccessTokenService
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.security.world import (
    API,
    Org,
    Principal,
    add_customer,
    build_org,
    create_ticket,
    expect,
)

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings(urls: StackUrls, migrated: None) -> Settings:
    return auth_settings(
        database_url=urls.app_db, redis_url=urls.redis, auth_rate_limit_per_minute=100_000
    )


@pytest.fixture(scope="module")
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(
        create_app(settings), base_url="https://testserver", raise_server_exceptions=False
    ) as test:
        yield test


@pytest.fixture(scope="module")
def tokens(settings: Settings) -> AccessTokenService:
    return AccessTokenService(settings)


@pytest.fixture
def org(client: TestClient, tokens: AccessTokenService) -> Org:
    return build_org(client, tokens, "cp")


def staff_ticket(client: TestClient, org: Org, ticket_id: uuid.UUID) -> dict[str, Any]:
    return expect(client.get(f"{API}/tickets/{ticket_id}", headers=org.admin.headers), 200)


def resolve(client: TestClient, org: Org, ticket_id: uuid.UUID) -> None:
    for version, target in ((1, "in_progress"), (2, "resolved")):
        expect(
            client.post(
                f"{API}/tickets/{ticket_id}/status",
                json={"status": target},
                headers={**org.admin.headers, "If-Match": f'"{version}"'},
            ),
            200,
        )


def rate(
    client: TestClient, who: Principal, ticket_id: uuid.UUID, rating: int, comment: str | None
) -> None:
    body: dict[str, Any] = {"rating": rating}
    if comment is not None:
        body["comment"] = comment
    expect(
        client.post(f"{API}/portal/tickets/{ticket_id}/feedback", json=body, headers=who.headers),
        201,
    )


def profile(client: TestClient, who: Principal, customer_id: object) -> Any:
    return client.get(f"{API}/customers/{customer_id}", headers=who.headers)


def test_profile_has_contact_details_ticket_counts_and_past_csat(
    client: TestClient, tokens: AccessTokenService, org: Org
) -> None:
    first, second = org.ticket_ids  # build_org gives the customer two open tickets
    third = create_ticket(client, org)
    resolve(client, org, first)
    resolve(client, org, second)
    rate(client, org.customer, first, 5, "Quick and friendly")
    rate(client, org.customer, second, 2, None)
    # Another customer of the same organisation: their tickets and ratings are not counted.
    other = add_customer(client, tokens, org)
    theirs = create_ticket(client, org, other)
    resolve(client, org, theirs)
    rate(client, other, theirs, 1, "Not counted")

    ticket = staff_ticket(client, org, third)
    body = expect(profile(client, org.agent, ticket["customer"]["id"]), 200)

    assert set(body) == {
        "id", "full_name", "email", "phone", "external_ref", "has_portal_account",
        "created_at", "tickets", "csat",
    }  # fmt: skip
    assert body["id"] == ticket["customer"]["id"]
    assert (body["full_name"], body["email"]) == (
        ticket["customer"]["full_name"],
        ticket["customer"]["email"],
    )
    assert (body["phone"], body["external_ref"], body["has_portal_account"]) == (None, None, True)
    assert body["tickets"] == {"total": 3, "open": 1, "resolved": 2}
    csat = body["csat"]
    assert (csat["ratings"], csat["satisfied"], csat["average"]) == (2, 1, 3.5)
    # Newest first, with the ticket each rating belongs to.
    references = {tid: staff_ticket(client, org, tid)["reference"] for tid in (first, second)}
    assert [
        (r["ticket_id"], r["reference"], r["rating"], r["comment"]) for r in csat["recent"]
    ] == [
        (str(second), references[second], 2, None),
        (str(first), references[first], 5, "Quick and friendly"),
    ]
    assert all(r["subject"] for r in csat["recent"])


def test_a_customer_without_ratings_has_no_average(client: TestClient, org: Org) -> None:
    ticket = staff_ticket(client, org, org.ticket_ids[0])
    body = expect(profile(client, org.admin, ticket["customer"]["id"]), 200)
    assert body["tickets"] == {"total": 2, "open": 2, "resolved": 0}
    assert body["csat"] == {"ratings": 0, "satisfied": 0, "average": None, "recent": []}


def test_only_staff_of_the_organisation_see_a_profile(
    client: TestClient, tokens: AccessTokenService, org: Org
) -> None:
    customer_id = staff_ticket(client, org, org.ticket_ids[0])["customer"]["id"]
    expect(profile(client, org.admin, customer_id), 200)
    expect(profile(client, org.agent, customer_id), 200)
    # Customers hold no tickets.read.all, not even for their own profile.
    assert profile(client, org.customer, customer_id).status_code == 403
    # Another organisation's staff, and an unknown id, get the same 404.
    outsider = build_org(client, tokens, "cp-other")
    assert profile(client, outsider.admin, customer_id).status_code == 404
    assert profile(client, org.admin, uuid.uuid4()).status_code == 404
    assert profile(client, org.admin, "not-a-uuid").status_code == 422
