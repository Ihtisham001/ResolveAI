"""P3-T6 customer feedback (FR-2.11) over HTTP against the real database.

One rating (1-5, optional comment) per resolved or closed ticket, by the ticket's customer.
Cross-organisation isolation and the role matrix are covered by the security harness
(security/registry.py); another customer's ticket by security/test_ticket_access.py.
"""

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.modules.auth.tokens import AccessTokenService
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app
from tests.integration.security.world import API, Org, build_org, expect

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
    return build_org(client, tokens, "fb")


def move(client: TestClient, org: Org, ticket_id: uuid.UUID, *statuses: str) -> None:
    version = expect(client.get(f"{API}/tickets/{ticket_id}", headers=org.admin.headers), 200)[
        "version"
    ]
    for target in statuses:
        version = expect(
            client.post(f"{API}/tickets/{ticket_id}/status", json={"status": target},
                        headers={**org.admin.headers, "If-Match": f'"{version}"'}),
            200,
        )["version"]  # fmt: skip


def rate(client: TestClient, org: Org, ticket_id: uuid.UUID, body: Any) -> Any:
    return client.post(
        f"{API}/portal/tickets/{ticket_id}/feedback", json=body, headers=org.customer.headers
    )


def detail(client: TestClient, org: Org, ticket_id: uuid.UUID) -> dict[str, Any]:
    return expect(
        client.get(f"{API}/portal/tickets/{ticket_id}", headers=org.customer.headers), 200
    )


def stored(urls: StackUrls, org: Org) -> list[tuple[Any, ...]]:
    with as_app(urls, org.id) as conn:
        return [
            tuple(row)
            for row in conn.execute(
                "SELECT ticket_id, customer_id, rating, comment FROM customer_feedback"
            ).fetchall()
        ]


@pytest.mark.parametrize("final", ["resolved", "closed"])
def test_a_resolved_or_closed_ticket_is_rated_once(
    client: TestClient, urls: StackUrls, org: Org, final: str
) -> None:
    ticket_id = org.ticket_ids[0]
    move(
        client,
        org,
        ticket_id,
        "in_progress",
        "resolved",
        *(["closed"] if final == "closed" else []),
    )
    before = detail(client, org, ticket_id)
    assert before["can_rate"] is True and before["feedback"] is None

    created = expect(rate(client, org, ticket_id, {"rating": 4, "comment": "  Quick fix.  "}), 201)
    assert (created["rating"], created["comment"]) == (4, "Quick fix.")
    after = detail(client, org, ticket_id)
    assert after["can_rate"] is False
    assert after["feedback"] == created
    assert after["status"] == final  # rating changes nothing else

    duplicate = rate(client, org, ticket_id, {"rating": 1})
    assert duplicate.status_code == 409, duplicate.text
    assert detail(client, org, ticket_id)["feedback"]["rating"] == 4
    rows = stored(urls, org)
    assert len(rows) == 1 and rows[0][2:] == (4, "Quick fix.")
    events = expect(
        client.get(f"{API}/tickets/{ticket_id}/events", headers=org.admin.headers), 200
    )["items"]
    assert events[-1]["event_type"] == "feedback_submitted"
    assert events[-1]["to_value"] == {"rating": 4}


def test_the_comment_is_optional(client: TestClient, org: Org) -> None:
    ticket_id = org.ticket_ids[0]
    move(client, org, ticket_id, "in_progress", "resolved")
    created = expect(rate(client, org, ticket_id, {"rating": 5}), 201)
    assert created["comment"] is None


@pytest.mark.parametrize("statuses", [(), ("in_progress",), ("in_progress", "pending")],
                         ids=["open", "in_progress", "pending"])  # fmt: skip
def test_active_tickets_cannot_be_rated(
    client: TestClient, urls: StackUrls, org: Org, statuses: tuple[str, ...]
) -> None:
    ticket_id = org.ticket_ids[0]
    move(client, org, ticket_id, *statuses)
    assert detail(client, org, ticket_id)["can_rate"] is False
    response = rate(client, org, ticket_id, {"rating": 5})
    assert response.status_code == 409, response.text
    assert stored(urls, org) == []


def test_an_escalated_ticket_cannot_be_rated(client: TestClient, urls: StackUrls, org: Org) -> None:
    ticket_id = org.ticket_ids[0]
    expect(
        client.post(f"{API}/tickets/{ticket_id}/escalate", json={"reason": "VIP"},
                    headers={**org.admin.headers, "If-Match": '"1"'}),
        200,
    )  # fmt: skip
    assert rate(client, org, ticket_id, {"rating": 3}).status_code == 409
    assert stored(urls, org) == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"rating": 0},
        {"rating": 6},
        {"rating": -1},
        {"rating": 3.5},
        {"rating": "5"},
        {"rating": True},
        {"rating": None},
        {"rating": 5, "comment": ""},
        {"rating": 5, "comment": "   "},
        {"rating": 5, "comment": "x" * 2001},
        {"rating": 5, "comment": 7},
        {"rating": 5, "extra": "field"},
    ],
    ids=["missing", "zero", "six", "negative", "fraction", "string", "bool", "null",
         "empty-comment", "blank-comment", "long-comment", "number-comment", "extra-field"],
)  # fmt: skip
def test_invalid_feedback_is_422_and_stores_nothing(
    client: TestClient, urls: StackUrls, org: Org, body: dict[str, Any]
) -> None:
    ticket_id = org.ticket_ids[0]
    move(client, org, ticket_id, "in_progress", "resolved")
    response = rate(client, org, ticket_id, body)
    assert response.status_code == 422, response.text
    assert stored(urls, org) == []
    assert detail(client, org, ticket_id)["can_rate"] is True


def test_a_comment_of_2000_characters_is_accepted(client: TestClient, org: Org) -> None:
    ticket_id = org.ticket_ids[0]
    move(client, org, ticket_id, "in_progress", "resolved")
    created = expect(rate(client, org, ticket_id, {"rating": 2, "comment": "y" * 2000}), 201)
    assert len(created["comment"]) == 2000


def test_a_missing_ticket_is_404(client: TestClient, org: Org) -> None:
    response = rate(client, org, uuid.uuid4(), {"rating": 5})
    assert response.status_code == 404, response.text


def test_staff_cannot_rate(client: TestClient, urls: StackUrls, org: Org) -> None:
    ticket_id = org.ticket_ids[0]
    move(client, org, ticket_id, "in_progress", "resolved")
    for who in (org.admin, org.agent):
        response = client.post(
            f"{API}/portal/tickets/{ticket_id}/feedback", json={"rating": 5}, headers=who.headers
        )
        assert response.status_code == 403, response.text
    assert stored(urls, org) == []


def test_concurrent_ratings_store_exactly_one(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    ticket_id = org.ticket_ids[0]
    move(client, org, ticket_id, "in_progress", "resolved")
    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = sorted(
            pool.map(
                lambda n: rate(client, org, ticket_id, {"rating": n}).status_code, [1, 2, 3, 4]
            )
        )
    assert codes == [201, 409, 409, 409]
    assert len(stored(urls, org)) == 1
