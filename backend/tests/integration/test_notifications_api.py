"""P4-T4 in-app notifications (FR-2.13) over HTTP against the real database.

Cross-organisation isolation and the permission matrix are covered by the security harness
(registry.py); these tests pin what a user sees, that it is only ever their own, and reading.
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
from tests.integration.security.world import API, Org, Principal, build_org, expect

pytestmark = pytest.mark.integration

REPLY = "Here is my order number, 4471-XY, and a photo of the parcel."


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
    return build_org(client, tokens, "nt")


def staff_post(
    client: TestClient, who: Principal, ticket_id: uuid.UUID, path: str, body: dict[str, Any]
) -> dict[str, Any]:
    version = expect(client.get(f"{API}/tickets/{ticket_id}", headers=who.headers), 200)["version"]
    return expect(
        client.post(
            f"{API}/tickets/{ticket_id}/{path}",
            json=body,
            headers={**who.headers, "If-Match": f'"{version}"'},
        ),
        200,
    )


def listed(client: TestClient, who: Principal, query: str = "") -> dict[str, Any]:
    return expect(client.get(f"{API}/notifications{query}", headers=who.headers), 200)


def unread(client: TestClient, who: Principal) -> int:
    body = expect(client.get(f"{API}/notifications/unread-count", headers=who.headers), 200)
    return int(body["unread"])


def mark(client: TestClient, who: Principal, body: dict[str, Any]) -> Any:
    return client.post(f"{API}/notifications/read", json=body, headers=who.headers)


def org_admin_name(client: TestClient, org: Org) -> str:
    me = expect(client.get(f"{API}/auth/me", headers=org.admin.headers), 200)
    return str(me["user"]["full_name"])


def test_assignment_reply_and_escalation_reach_the_right_people_as_pointers(
    client: TestClient, org: Org
) -> None:
    first, second = org.ticket_ids
    staff_post(client, org.admin, first, "assign", {"assignee_id": str(org.agent.user_id)})
    expect(
        client.post(
            f"{API}/portal/tickets/{first}/messages",
            json={"body": REPLY},
            headers=org.customer.headers,
        ),
        201,
    )
    staff_post(client, org.agent, second, "escalate", {"reason": "Needs a refund approval"})

    references = {
        tid: expect(client.get(f"{API}/tickets/{tid}", headers=org.admin.headers), 200)["reference"]
        for tid in (first, second)
    }
    customer_name = expect(client.get(f"{API}/tickets/{first}", headers=org.admin.headers), 200)[
        "customer"
    ]["full_name"]

    agent = listed(client, org.agent)
    assert agent["next_cursor"] is None
    # Newest first: the customer's reply, then the assignment.
    assert [
        (n["type"], n["ticket_id"], n["reference"], n["actor"]["full_name"], n["read_at"])
        for n in agent["items"]
    ] == [
        ("customer_replied", str(first), references[first], customer_name, None),
        ("ticket_assigned", str(first), references[first], org_admin_name(client, org), None),
    ]
    assert set(agent["items"][0]) == {
        "id", "type", "ticket_id", "reference", "actor", "read_at", "created_at",
    }  # fmt: skip

    admin = listed(client, org.admin)
    assert [(n["type"], n["ticket_id"]) for n in admin["items"]] == [
        ("ticket_escalated", str(second))
    ]
    # A notification is a pointer: neither the reply nor the escalation reason is in it.
    for who in (org.agent, org.admin):
        text = client.get(f"{API}/notifications", headers=who.headers).text
        assert REPLY not in text and "refund approval" not in text
    assert (unread(client, org.agent), unread(client, org.admin)) == (2, 1)


def test_reading_changes_only_the_callers_own_notifications(client: TestClient, org: Org) -> None:
    first, second = org.ticket_ids
    staff_post(client, org.admin, first, "assign", {"assignee_id": str(org.agent.user_id)})
    staff_post(client, org.admin, second, "assign", {"assignee_id": str(org.agent.user_id)})
    staff_post(client, org.agent, second, "escalate", {"reason": "Supervisor needed"})
    newest, oldest = (n["id"] for n in listed(client, org.agent)["items"])
    [admins] = (n["id"] for n in listed(client, org.admin)["items"])

    # Someone else's id (and an unknown one) is ignored: nothing changes, nothing is revealed.
    body = expect(mark(client, org.admin, {"ids": [newest, str(uuid.uuid4())]}), 200)
    assert body == {"unread": 1}
    assert unread(client, org.agent) == 2

    # The agent reads one, then the unread filter and the count agree.
    assert expect(mark(client, org.agent, {"ids": [oldest]}), 200) == {"unread": 1}
    items = listed(client, org.agent)["items"]
    assert [n["read_at"] is not None for n in items] == [False, True]
    assert [n["id"] for n in listed(client, org.agent, "?unread=true")["items"]] == [newest]

    # Mark all: idempotent, and the admin's notification is untouched.
    assert expect(mark(client, org.agent, {"all": True}), 200) == {"unread": 0}
    assert expect(mark(client, org.agent, {"all": True}), 200) == {"unread": 0}
    assert listed(client, org.agent, "?unread=true")["items"] == []
    assert [n["id"] for n in listed(client, org.admin, "?unread=true")["items"]] == [admins]


def test_the_list_pages_newest_first(client: TestClient, org: Org) -> None:
    for ticket_id in org.ticket_ids:
        staff_post(client, org.admin, ticket_id, "assign", {"assignee_id": str(org.agent.user_id)})
    page = listed(client, org.agent, "?limit=1")
    assert len(page["items"]) == 1 and page["next_cursor"] == page["items"][0]["id"]
    rest = listed(client, org.agent, f"?limit=1&cursor={page['next_cursor']}")
    assert rest["next_cursor"] is None
    assert [rest["items"][0]["ticket_id"], page["items"][0]["ticket_id"]] == [
        str(t) for t in org.ticket_ids
    ]


@pytest.mark.parametrize(
    "body",
    [{}, {"all": False}, {"ids": [], "all": False}, {"ids": [str(uuid.uuid4())], "all": True}],
    ids=["nothing", "all-false", "empty-ids", "both"],
)
def test_mark_read_needs_ids_or_all(client: TestClient, org: Org, body: dict[str, Any]) -> None:
    assert mark(client, org.agent, body).status_code == 422


def test_at_most_100_ids_and_staff_only(client: TestClient, org: Org) -> None:
    too_many = [str(uuid.uuid4()) for _ in range(101)]
    assert mark(client, org.agent, {"ids": too_many}).status_code == 422
    assert mark(client, org.agent, {"ids": too_many[:100]}).status_code == 200
    for path in ("/notifications", "/notifications/unread-count"):
        assert client.get(f"{API}{path}", headers=org.customer.headers).status_code == 403
    assert mark(client, org.customer, {"all": True}).status_code == 403
