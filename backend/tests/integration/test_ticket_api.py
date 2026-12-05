"""P3-T3 ticket API over HTTP against the real database and Redis.

Creation and references, the customer portal (own tickets, replies, reopen, close), staff
changes (If-Match, status, assignment, escalation, messages, notes), events, notifications,
categories and concurrency. Cross-organisation isolation and the per-role permission matrix of
every route are covered by the security harness (security/registry.py); customer-vs-customer
isolation and internal-note visibility by security/test_ticket_access.py.
"""

import re
import secrets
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
from tests.integration.identity import as_app, as_owner
from tests.integration.security.world import (
    API,
    Org,
    Principal,
    add_customer,
    add_staff,
    build_org,
    create_ticket,
    expect,
)

pytestmark = pytest.mark.integration

REFERENCE = re.compile(r"^[A-Z0-9]{1,10}-[0-9]{6,}$")
NEW = {
    "subject": "Refund not received",
    "description": "I returned the item two weeks ago and have not been refunded yet.",
}


@pytest.fixture(scope="module")
def settings(urls: StackUrls, migrated: None) -> Settings:
    return auth_settings(
        database_url=urls.app_db,
        redis_url=urls.redis,
        auth_rate_limit_per_minute=100_000,
        public_app_url="https://app.test/",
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
    """A fresh organisation per test (admin, agent, customer, two tickets, categories)."""
    return build_org(client, tokens, "tk")


# ------------------------------------------------------------------------------ helpers


def ticket(client: TestClient, org: Org, ticket_id: uuid.UUID) -> dict[str, Any]:
    return expect(client.get(f"{API}/tickets/{ticket_id}", headers=org.admin.headers), 200)


def staff(
    client: TestClient,
    who: Principal,
    method: str,
    path: str,
    json: dict[str, Any] | None = None,
    *,
    version: int | None = None,
) -> Any:
    headers = dict(who.headers)
    if version is not None:
        headers["If-Match"] = f'"{version}"'
    return client.request(method, f"{API}{path}", json=json, headers=headers)


def move(client: TestClient, org: Org, ticket_id: uuid.UUID, *statuses: str) -> dict[str, Any]:
    """Walk a ticket through ``statuses`` as the admin."""
    body = ticket(client, org, ticket_id)
    for target in statuses:
        body = expect(
            staff(client, org.admin, "POST", f"/tickets/{ticket_id}/status",
                  {"status": target}, version=body["version"]),
            200,
        )  # fmt: skip
    return body


def events(client: TestClient, org: Org, ticket_id: uuid.UUID) -> list[dict[str, Any]]:
    body = expect(client.get(f"{API}/tickets/{ticket_id}/events", headers=org.admin.headers), 200)
    return list(body["items"])


def notifications(urls: StackUrls, org: Org, user_id: uuid.UUID) -> list[tuple[str, Any]]:
    with as_app(urls, org.id) as conn:
        rows = conn.execute(
            "SELECT type, payload FROM notifications WHERE user_id = %s ORDER BY id", (user_id,)
        ).fetchall()
    return [(row[0], row[1]) for row in rows]


def portal_messages(client: TestClient, who: Principal, ticket_id: uuid.UUID) -> list[Any]:
    body = expect(
        client.get(f"{API}/portal/tickets/{ticket_id}/messages", headers=who.headers), 200
    )
    return list(body["items"])


def rows(response: Any) -> list[dict[str, Any]]:
    """A 200 response whose body is a JSON list."""
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, list)
    return body


def category_id(client: TestClient, org: Org, key: str) -> uuid.UUID:
    listed = rows(client.get(f"{API}/ticket-categories", headers=org.admin.headers))
    return uuid.UUID(next(row["id"] for row in listed if row["key"] == key))


# ----------------------------------------------------------------------------- creation


def test_create_returns_the_customer_view_with_a_sequential_reference(
    client: TestClient, org: Org
) -> None:
    first = expect(
        client.post(f"{API}/portal/tickets", json=NEW, headers=org.customer.headers), 201
    )
    second = expect(
        client.post(f"{API}/portal/tickets", json=NEW, headers=org.customer.headers), 201
    )
    assert REFERENCE.match(first["reference"])
    prefix, number = first["reference"].split("-")
    assert prefix == re.sub(r"[^A-Z0-9]", "", org.slug.upper())[:10]
    # build_org created two tickets before these: numbers 1 and 2.
    assert number == "000003"
    assert second["reference"] == f"{prefix}-000004"
    assert first["status"] == "open" and first["category"] is None
    assert first["subject"] == NEW["subject"] and first["description"] == NEW["description"]
    assert first["can_reopen"] is False
    # The customer view carries no internal fields.
    for internal in ("priority", "assignee", "version", "escalated", "customer"):
        assert internal not in first


def test_create_stores_the_description_as_the_first_message_and_a_created_event(
    client: TestClient, org: Org
) -> None:
    body = expect(client.post(f"{API}/portal/tickets", json=NEW, headers=org.customer.headers), 201)
    ticket_id = uuid.UUID(body["id"])
    staff_view = ticket(client, org, ticket_id)
    assert staff_view["priority"] == "medium" and staff_view["priority_source"] == "default"
    assert staff_view["source"] == "portal" and staff_view["version"] == 1
    messages = portal_messages(client, org.customer, ticket_id)
    assert [(m["author_type"], m["body"]) for m in messages] == [("customer", NEW["description"])]
    [created] = events(client, org, ticket_id)
    assert created["event_type"] == "created"
    assert created["actor"]["id"] == str(org.customer.user_id)
    assert created["to_value"] == {"status": "open", "priority": "medium", "category_id": None}
    assert created["metadata"] == {"source": "portal"}


def test_customer_may_choose_an_active_category(client: TestClient, org: Org) -> None:
    refunds = category_id(client, org, "refund_requests")
    body = expect(
        client.post(f"{API}/portal/tickets", json={**NEW, "category_id": str(refunds)},
                    headers=org.customer.headers),
        201,
    )  # fmt: skip
    assert body["category"] == {
        "id": str(refunds),
        "key": "refund_requests",
        "name": "Refund Requests",
    }
    staff_view = ticket(client, org, uuid.UUID(body["id"]))
    assert staff_view["category_source"] == "customer"


def test_inactive_unknown_and_foreign_categories_are_rejected(
    client: TestClient, tokens: AccessTokenService, org: Org
) -> None:
    inactive = category_id(client, org, "delivery_issues")
    expect(
        client.patch(f"{API}/ticket-categories/{inactive}", json={"is_active": False},
                     headers=org.admin.headers),
        200,
    )  # fmt: skip
    other = build_org(client, tokens, "tk-other")
    foreign = next(iter(other.category_ids))
    for candidate in (inactive, uuid.uuid4(), foreign):
        response = client.post(
            f"{API}/portal/tickets", json={**NEW, "category_id": str(candidate)},
            headers=org.customer.headers,
        )  # fmt: skip
        assert response.status_code == 422, response.text
        assert response.json()["errors"][0]["loc"] == ["body", "category_id"]
        assert str(candidate) not in response.text  # never echoed


@pytest.mark.parametrize(
    "changes",
    [
        {"subject": "Hi"},
        {"description": "Too short"},
        {"description": None},
        {"organization_id": "00000000-0000-0000-0000-000000000000"},
        {"source": "import"},
    ],
)
def test_invalid_creations_are_422_and_create_nothing(
    client: TestClient, org: Org, changes: dict[str, Any]
) -> None:
    before = expect(client.get(f"{API}/tickets", headers=org.admin.headers), 200)["items"]
    response = client.post(
        f"{API}/portal/tickets", json={**NEW, **changes}, headers=org.customer.headers
    )
    assert response.status_code == 422, response.text
    assert expect(client.get(f"{API}/tickets", headers=org.admin.headers), 200)["items"] == before


def test_concurrent_creations_get_distinct_consecutive_references(
    client: TestClient, org: Org
) -> None:
    def create(_: int) -> str:
        response = client.post(f"{API}/portal/tickets", json=NEW, headers=org.customer.headers)
        assert response.status_code == 201, response.text
        return str(response.json()["reference"])

    with ThreadPoolExecutor(max_workers=8) as pool:
        references = list(pool.map(create, range(16)))
    numbers = sorted(int(reference.split("-")[1]) for reference in references)
    assert numbers == list(range(3, 19))  # no duplicates, no gaps (two tickets came before)


# ------------------------------------------------------------------------ customer portal


def test_customer_lists_own_tickets_newest_first_with_paging_and_filters(
    client: TestClient, org: Org
) -> None:
    page = expect(client.get(f"{API}/portal/tickets", headers=org.customer.headers), 200)
    assert [item["id"] for item in page["items"]] == [str(i) for i in reversed(org.ticket_ids)]
    assert page["next_cursor"] is None

    first = expect(
        client.get(f"{API}/portal/tickets", params={"limit": 1}, headers=org.customer.headers), 200
    )
    assert [item["id"] for item in first["items"]] == [str(org.ticket_ids[1])]
    rest = expect(
        client.get(f"{API}/portal/tickets", params={"limit": 1, "cursor": first["next_cursor"]},
                   headers=org.customer.headers),
        200,
    )  # fmt: skip
    assert [item["id"] for item in rest["items"]] == [str(org.ticket_ids[0])]

    move(client, org, org.ticket_ids[0], "in_progress", "resolved")
    resolved = expect(
        client.get(f"{API}/portal/tickets", params={"status": "resolved"},
                   headers=org.customer.headers),
        200,
    )  # fmt: skip
    assert [item["id"] for item in resolved["items"]] == [str(org.ticket_ids[0])]
    reference = ticket(client, org, org.ticket_ids[1])["reference"]
    by_reference = expect(
        client.get(f"{API}/portal/tickets", params={"reference": reference.lower()},
                   headers=org.customer.headers),
        200,
    )  # fmt: skip
    assert [item["id"] for item in by_reference["items"]] == [str(org.ticket_ids[1])]


def test_customers_see_escalated_tickets_as_in_progress(client: TestClient, org: Org) -> None:
    ticket_id = org.ticket_ids[0]
    expect(
        staff(client, org.agent, "POST", f"/tickets/{ticket_id}/escalate",
              {"reason": "Payment provider outage"}, version=1),
        200,
    )  # fmt: skip
    detail = expect(
        client.get(f"{API}/portal/tickets/{ticket_id}", headers=org.customer.headers), 200
    )
    assert detail["status"] == "in_progress"
    assert "escalat" not in str(detail).lower()
    listed = expect(
        client.get(f"{API}/portal/tickets", params={"status": "in_progress"},
                   headers=org.customer.headers),
        200,
    )  # fmt: skip
    assert [item["id"] for item in listed["items"]] == [str(ticket_id)]
    assert {item["status"] for item in listed["items"]} == {"in_progress"}
    escalated = client.get(
        f"{API}/portal/tickets", params={"status": "escalated"}, headers=org.customer.headers
    )
    assert escalated.status_code == 422


def test_a_customer_reply_on_pending_resumes_the_ticket_and_notifies_the_assignee(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    ticket_id = org.ticket_ids[0]
    expect(
        staff(client, org.agent, "POST", f"/tickets/{ticket_id}/assign", {"assignee_id": "me"},
              version=1),
        200,
    )  # fmt: skip
    move(client, org, ticket_id, "in_progress", "pending")
    reply = expect(
        client.post(f"{API}/portal/tickets/{ticket_id}/messages",
                    json={"body": "  Here is the receipt you asked for.  "},
                    headers=org.customer.headers),
        201,
    )  # fmt: skip
    assert reply["body"] == "Here is the receipt you asked for."
    assert reply["author_type"] == "customer" and reply["author_name"] == "Cara Customer"
    assert ticket(client, org, ticket_id)["status"] == "in_progress"
    last = events(client, org, ticket_id)[-1]
    assert (last["event_type"], last["from_value"], last["to_value"], last["metadata"]) == (
        "status_changed",
        {"status": "pending"},
        {"status": "in_progress"},
        {"trigger": "customer_reply"},
    )
    kinds = [kind for kind, _ in notifications(urls, org, org.agent.user_id)]
    assert kinds == ["customer_replied"]  # self-assignment notifies nobody


@pytest.mark.parametrize(("path", "expected"), [("resolved", 409), ("closed", 409)])
def test_customers_cannot_reply_to_resolved_or_closed_tickets(
    client: TestClient, org: Org, path: str, expected: int
) -> None:
    ticket_id = org.ticket_ids[0]
    move(
        client,
        org,
        ticket_id,
        *(["in_progress", "resolved"] + (["closed"] if path == "closed" else [])),
    )
    response = client.post(
        f"{API}/portal/tickets/{ticket_id}/messages", json={"body": "Hello?"},
        headers=org.customer.headers,
    )  # fmt: skip
    assert response.status_code == expected, response.text
    assert len(portal_messages(client, org.customer, ticket_id)) == 1


def test_reopen_within_the_window(client: TestClient, urls: StackUrls, org: Org) -> None:
    ticket_id = org.ticket_ids[0]
    resolved = move(client, org, ticket_id, "in_progress", "resolved")
    assert resolved["resolved_at"] and resolved["first_resolved_at"]
    detail = expect(
        client.get(f"{API}/portal/tickets/{ticket_id}", headers=org.customer.headers), 200
    )
    assert detail["can_reopen"] is True and detail["reopen_until"]
    reopened = expect(
        client.post(f"{API}/portal/tickets/{ticket_id}/reopen",
                    json={"message": "The refund bounced back."}, headers=org.customer.headers),
        200,
    )  # fmt: skip
    assert reopened["status"] == "open" and reopened["resolved_at"] is None
    staff_view = ticket(client, org, ticket_id)
    assert staff_view["reopen_count"] == 1
    assert staff_view["first_resolved_at"] == resolved["first_resolved_at"]  # kept for analytics
    last = events(client, org, ticket_id)[-1]
    assert last["event_type"] == "reopened" and last["metadata"] == {"reopen_count": 1}
    bodies = [m["body"] for m in portal_messages(client, org.customer, ticket_id)]
    assert bodies[-1] == "The refund bounced back."
    # A ticket that is not resolved cannot be reopened.
    again = client.post(
        f"{API}/portal/tickets/{ticket_id}/reopen", json={"message": "again"},
        headers=org.customer.headers,
    )  # fmt: skip
    assert again.status_code == 409


def test_reopen_after_the_window_or_of_a_closed_ticket_is_409(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    late, closed = org.ticket_ids
    move(client, org, late, "in_progress", "resolved")
    move(client, org, closed, "in_progress", "resolved", "closed")
    with as_owner(urls, org.id) as conn:
        changed = conn.execute(
            "UPDATE organizations SET settings = settings || '{\"reopen_window_days\": 0}' "
            "WHERE id = %s",
            (org.id,),
        ).rowcount
    assert changed == 1
    detail = expect(client.get(f"{API}/portal/tickets/{late}", headers=org.customer.headers), 200)
    assert detail["can_reopen"] is False and detail["reopen_until"] is None
    for ticket_id in (late, closed):
        response = client.post(
            f"{API}/portal/tickets/{ticket_id}/reopen", json={"message": "Please reopen"},
            headers=org.customer.headers,
        )  # fmt: skip
        assert response.status_code == 409, response.text
    assert ticket(client, org, late)["status"] == "resolved"
    assert ticket(client, org, closed)["status"] == "closed"


def test_customer_closes_a_resolved_ticket_only(client: TestClient, org: Org) -> None:
    open_id, resolved_id = org.ticket_ids
    move(client, org, resolved_id, "in_progress", "resolved")
    response = client.post(f"{API}/portal/tickets/{open_id}/close", headers=org.customer.headers)
    assert response.status_code == 409
    closed = expect(
        client.post(f"{API}/portal/tickets/{resolved_id}/close", headers=org.customer.headers),
        200,
    )
    assert closed["status"] == "closed" and closed["closed_at"]
    last = events(client, org, resolved_id)[-1]
    assert last["to_value"] == {"status": "closed"}
    assert last["metadata"] == {"trigger": "customer_confirmed"}


def test_portal_categories_list_active_categories_only(client: TestClient, org: Org) -> None:
    inactive = category_id(client, org, "general_enquiries")
    expect(
        client.patch(f"{API}/ticket-categories/{inactive}", json={"is_active": False},
                     headers=org.admin.headers),
        200,
    )  # fmt: skip
    listed = rows(client.get(f"{API}/portal/categories", headers=org.customer.headers))
    ids = {row["id"] for row in listed}
    assert len(ids) == 7 and str(inactive) not in ids
    assert set(listed[0]) == {"id", "key", "name"}


# ---------------------------------------------------------------------------- staff list


def test_staff_list_filters(client: TestClient, tokens: AccessTokenService, org: Org) -> None:
    first, second = org.ticket_ids
    other_customer = add_customer(client, tokens, org)
    third = create_ticket(client, org, other_customer)
    expect(staff(client, org.agent, "POST", f"/tickets/{first}/assign", {"assignee_id": "me"},
                 version=1), 200)  # fmt: skip
    access = str(category_id(client, org, "account_access"))
    expect(staff(client, org.admin, "PATCH", f"/tickets/{second}",
                 {"priority": "critical", "category_id": access}, version=1), 200)  # fmt: skip

    def ids(**params: Any) -> list[str]:
        body = expect(client.get(f"{API}/tickets", params=params, headers=org.agent.headers), 200)
        return [item["id"] for item in body["items"]]

    assert ids() == [str(third), str(second), str(first)]
    assert ids(assignee_id="me") == [str(first)]
    assert ids(assignee_id=str(org.agent.user_id)) == [str(first)]
    assert ids(assignee_id="none") == [str(third), str(second)]
    assert ids(priority="critical") == [str(second)]
    assert ids(priority=["critical", "medium"]) == [str(third), str(second), str(first)]
    assert ids(category_id=str(category_id(client, org, "account_access"))) == [str(second)]
    assert ids(status="open") == [str(third), str(second), str(first)]
    assert ids(status="closed") == []
    customer = ticket(client, org, third)["customer"]
    assert ids(customer_id=customer["id"]) == [str(third)]
    assert ids(reference=ticket(client, org, first)["reference"]) == [str(first)]
    for bad in ({"status": "bogus"}, {"assignee_id": "someone"}, {"reference": "nope"},
                {"limit": 0}, {"cursor": "not-a-uuid"}):  # fmt: skip
        response = client.get(f"{API}/tickets", params=bad, headers=org.agent.headers)
        assert response.status_code in (400, 422), (bad, response.status_code)


def test_staff_detail_carries_the_version_as_etag(client: TestClient, org: Org) -> None:
    response = client.get(f"{API}/tickets/{org.ticket_ids[0]}", headers=org.agent.headers)
    assert response.status_code == 200
    body = response.json()
    assert response.headers["etag"] == '"1"' and body["version"] == 1
    assert body["customer"]["full_name"] == "Cara Customer"
    assert body["assignee"] is None and body["category"] is None


# ---------------------------------------------------------------------- staff changes


def test_changes_need_if_match_and_the_current_version(client: TestClient, org: Org) -> None:
    ticket_id = org.ticket_ids[0]
    path = f"/tickets/{ticket_id}"
    missing = staff(client, org.agent, "PATCH", path, {"priority": "high"})
    assert missing.status_code == 428
    assert missing.json()["type"].endswith("#precondition-required")
    assert (
        staff(client, org.agent, "PATCH", path, {"priority": "high"}, version=None).status_code
        == 428
    )
    bad = client.patch(f"{API}{path}", json={"priority": "high"},
                       headers={**org.agent.headers, "If-Match": "*"})  # fmt: skip
    assert bad.status_code == 400

    ok = staff(client, org.agent, "PATCH", path, {"priority": "high"}, version=1)
    assert ok.status_code == 200 and ok.headers["etag"] == '"2"'
    stale = staff(client, org.agent, "PATCH", path, {"priority": "low"}, version=1)
    assert stale.status_code == 409 and stale.json()["type"].endswith("#conflict")
    assert ticket(client, org, ticket_id)["priority"] == "high"
    for route, body in (("/status", {"status": "in_progress"}), ("/assign", {"assignee_id": "me"}),
                        ("/escalate", {"reason": "x"})):  # fmt: skip
        assert staff(client, org.agent, "POST", path + route, body, version=1).status_code == 409
        assert staff(client, org.agent, "POST", path + route, body).status_code == 428
    assert ticket(client, org, ticket_id)["version"] == 2


def test_concurrent_changes_with_one_version_let_exactly_one_win(
    client: TestClient, org: Org
) -> None:
    ticket_id = org.ticket_ids[0]

    def change(priority: str) -> int:
        return int(staff(client, org.agent, "PATCH", f"/tickets/{ticket_id}",
                         {"priority": priority}, version=1).status_code)  # fmt: skip

    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = sorted(pool.map(change, ["low", "high", "critical", "low"]))
    assert statuses == [200, 409, 409, 409]
    after = ticket(client, org, ticket_id)
    assert after["version"] == 2
    assert [e["event_type"] for e in events(client, org, ticket_id)] == [
        "created",
        "priority_changed",
    ]


def test_priority_and_category_changes_are_recorded(client: TestClient, org: Org) -> None:
    ticket_id = org.ticket_ids[0]
    payments = category_id(client, org, "payment_issues")
    body = expect(
        staff(client, org.agent, "PATCH", f"/tickets/{ticket_id}",
              {"priority": "high", "category_id": str(payments)}, version=1),
        200,
    )  # fmt: skip
    assert (body["priority"], body["priority_source"]) == ("high", "agent")
    assert (body["category"]["id"], body["category_source"]) == (str(payments), "agent")
    # Same values again: nothing changes, no event, no new version.
    same = expect(
        staff(client, org.agent, "PATCH", f"/tickets/{ticket_id}",
              {"priority": "high", "category_id": str(payments)}, version=2),
        200,
    )  # fmt: skip
    assert same["version"] == 2
    cleared = expect(
        staff(
            client, org.agent, "PATCH", f"/tickets/{ticket_id}", {"category_id": None}, version=2
        ),
        200,
    )
    assert cleared["category"] is None and cleared["category_source"] is None
    history = [
        (e["event_type"], e["from_value"], e["to_value"]) for e in events(client, org, ticket_id)
    ]
    assert history[1:] == [
        ("priority_changed", {"priority": "medium", "source": "default"},
         {"priority": "high", "source": "agent"}),
        ("category_changed", {"category_id": None, "source": None},
         {"category_id": str(payments), "source": "agent"}),
        ("category_changed", {"category_id": str(payments), "source": "agent"},
         {"category_id": None, "source": None}),
    ]  # fmt: skip


def test_status_changes_follow_the_table_and_keep_times(client: TestClient, org: Org) -> None:
    ticket_id = org.ticket_ids[0]
    invalid = staff(client, org.agent, "POST", f"/tickets/{ticket_id}/status",
                    {"status": "resolved"}, version=1)  # fmt: skip
    assert invalid.status_code == 409 and "open to resolved" in invalid.json()["detail"]
    body = expect(
        staff(client, org.agent, "POST", f"/tickets/{ticket_id}/status",
              {"status": "in_progress", "reason": "Looking into it"}, version=1),
        200,
    )  # fmt: skip
    assert body["status"] == "in_progress"
    resolved = move(client, org, ticket_id, "resolved")
    assert resolved["resolved_at"] == resolved["first_resolved_at"]
    closed = move(client, org, ticket_id, "closed")
    assert closed["closed_at"] and closed["resolved_at"] == resolved["resolved_at"]
    log = [(e["event_type"], e["to_value"], e["metadata"]) for e in events(client, org, ticket_id)]
    assert log[1] == ("status_changed", {"status": "in_progress"}, {"reason": "Looking into it"})
    assert [entry[1] for entry in log[2:]] == [{"status": "resolved"}, {"status": "closed"}]
    # Closed is final: every change is a conflict.
    v = closed["version"]
    for method, route, payload in (
        ("POST", "/status", {"status": "in_progress"}),
        ("PATCH", "", {"priority": "low"}),
        ("POST", "/assign", {"assignee_id": "me"}),
        ("POST", "/escalate", {"reason": "late"}),
    ):
        response = staff(
            client, org.admin, method, f"/tickets/{ticket_id}{route}", payload, version=v
        )
        assert response.status_code == 409, (route, response.text)


def test_next_statuses_are_exactly_what_the_status_route_accepts(
    client: TestClient, org: Org
) -> None:
    """P4-T2: the workspace offers ``next_statuses``. Along a path through every status, each
    offered move is accepted (the path takes one per step) and every other one is refused.
    P4-T3: ``can_escalate`` likewise; where it is false, the escalate route refuses (409)."""
    ticket_id = org.ticket_ids[0]
    targets = ("in_progress", "pending", "resolved", "closed")
    path = [
        ("status", "in_progress"),
        ("status", "pending"),
        ("escalate", None),
        ("status", "in_progress"),
        ("status", "resolved"),
        ("status", "closed"),
    ]
    body = ticket(client, org, ticket_id)
    seen = []
    for action, target in [*path, (None, None)]:
        offered = body["next_statuses"]
        seen.append((body["status"], offered, body["can_escalate"]))
        if not body["can_escalate"]:
            response = staff(client, org.agent, "POST", f"/tickets/{ticket_id}/escalate",
                             {"reason": "Needs a supervisor"}, version=body["version"])  # fmt: skip
            assert response.status_code == 409, (body["status"], response.text)
        for refused in sorted(set(targets) - set(offered)):
            response = staff(client, org.agent, "POST", f"/tickets/{ticket_id}/status",
                             {"status": refused}, version=body["version"])  # fmt: skip
            assert response.status_code == 409, (body["status"], refused, response.text)
        if action == "status":
            assert target in offered, (body["status"], target)
            body = expect(
                staff(client, org.agent, "POST", f"/tickets/{ticket_id}/status",
                      {"status": target}, version=body["version"]),
                200,
            )  # fmt: skip
        elif action == "escalate":
            assert body["can_escalate"], body["status"]
            body = expect(
                staff(client, org.agent, "POST", f"/tickets/{ticket_id}/escalate",
                      {"reason": "Needs a supervisor"}, version=body["version"]),
                200,
            )  # fmt: skip
    assert seen == [
        ("open", ["in_progress"], True),
        ("in_progress", ["pending", "resolved"], True),
        ("pending", ["in_progress", "resolved"], True),
        ("escalated", ["in_progress", "resolved"], False),
        ("in_progress", ["pending", "resolved"], True),
        ("resolved", ["closed"], False),
        ("closed", [], False),
    ]
    # The list summary stays lean: next_statuses and can_escalate are on the detail only.
    listed = expect(client.get(f"{API}/tickets", headers=org.admin.headers), 200)["items"]
    assert all("next_statuses" not in item and "can_escalate" not in item for item in listed)


def test_assignment_rules_and_notifications(
    client: TestClient, tokens: AccessTokenService, urls: StackUrls, org: Org
) -> None:
    ticket_id = org.ticket_ids[0]
    path = f"/tickets/{ticket_id}/assign"
    second_agent = add_staff(client, tokens, org, "agent")
    # Without tickets.assign.any an agent may not assign someone else.
    denied = staff(
        client, org.agent, "POST", path, {"assignee_id": str(second_agent.user_id)}, version=1
    )
    assert denied.status_code == 403
    # Admins may; the assignee is notified, with ids only.
    body = expect(staff(client, org.admin, "POST", path,
                        {"assignee_id": str(second_agent.user_id)}, version=1), 200)  # fmt: skip
    assert body["assignee"] == {"id": str(second_agent.user_id), "full_name": "Sam Staff"}
    [(kind, payload)] = notifications(urls, org, second_agent.user_id)
    assert kind == "ticket_assigned"
    assert payload == {"ticket_id": str(ticket_id), "reference": body["reference"],
                       "actor_user_id": str(org.admin.user_id)}  # fmt: skip
    # Another agent cannot take it over or release it.
    for target in ("me", None):
        response = staff(client, org.agent, "POST", path, {"assignee_id": target}, version=2)
        assert response.status_code == 403, target
    # The assignee may release it; then anyone with assign.self may take it.
    expect(staff(client, second_agent, "POST", path, {"assignee_id": None}, version=2), 200)
    taken = expect(staff(client, org.agent, "POST", path, {"assignee_id": "me"}, version=3), 200)
    assert taken["assignee"]["id"] == str(org.agent.user_id)
    assert notifications(urls, org, org.agent.user_id) == []  # self-assignment
    # Only active staff can be assignees.
    for invalid in (org.customer.user_id, uuid.uuid4()):  # a customer, an unknown user
        response = staff(client, org.admin, "POST", path, {"assignee_id": str(invalid)}, version=4)
        assert response.status_code == 422, response.text
    history = [(e["from_value"], e["to_value"]) for e in events(client, org, ticket_id)
               if e["event_type"] == "assigned"]  # fmt: skip
    assert history == [
        ({"assignee_id": None}, {"assignee_id": str(second_agent.user_id)}),
        ({"assignee_id": str(second_agent.user_id)}, {"assignee_id": None}),
        ({"assignee_id": None}, {"assignee_id": str(org.agent.user_id)}),
    ]


def test_escalation_needs_a_reason_and_notifies_admins(
    client: TestClient, tokens: AccessTokenService, urls: StackUrls, org: Org
) -> None:
    ticket_id = org.ticket_ids[0]
    second_admin = add_staff(client, tokens, org, "admin")
    path = f"/tickets/{ticket_id}/escalate"
    for body in ({}, {"reason": "   "}):
        assert staff(client, org.agent, "POST", path, body, version=1).status_code == 422
    escalated = expect(
        staff(client, org.agent, "POST", path, {"reason": "Charged twice"}, version=1), 200
    )
    assert escalated["status"] == "escalated" and escalated["escalated"] is True
    last = events(client, org, ticket_id)[-1]
    assert (last["event_type"], last["metadata"]) == ("escalated", {"reason": "Charged twice"})
    for admin in (org.admin, second_admin):
        assert [kind for kind, _ in notifications(urls, org, admin.user_id)] == ["ticket_escalated"]
    assert notifications(urls, org, org.agent.user_id) == []  # not the escalating agent
    # Escalated -> In Progress keeps the "ever escalated" flag; escalating a resolved ticket fails.
    resumed = move(client, org, ticket_id, "in_progress", "resolved")
    assert resumed["escalated"] is True
    again = staff(client, org.agent, "POST", path, {"reason": "again"}, version=resumed["version"])
    assert again.status_code == 409


def test_only_active_staff_of_the_organisation_can_be_assigned(
    client: TestClient, tokens: AccessTokenService, urls: StackUrls, org: Org
) -> None:
    """P4-T3: the admin picker lists active staff, but the server decides. A colleague who
    was disabled meanwhile, or staff of another organisation, is refused like an unknown id,
    and the refusal changes nothing: no new version, no event, no notification."""
    ticket_id = org.ticket_ids[0]
    disabled = add_staff(client, tokens, org, "agent")
    expect(client.patch(f"{API}/users/{disabled.user_id}", json={"status": "disabled"},
                        headers=org.admin.headers), 200)  # fmt: skip
    outsider = build_org(client, tokens, "tk-other").agent
    for candidate in (disabled, outsider):
        response = staff(client, org.admin, "POST", f"/tickets/{ticket_id}/assign",
                         {"assignee_id": str(candidate.user_id)}, version=1)  # fmt: skip
        assert response.status_code == 422, response.text
        assert response.json()["errors"][0]["loc"][-1] == "assignee_id"
        assert notifications(urls, org, candidate.user_id) == []
    body = ticket(client, org, ticket_id)
    assert (body["version"], body["assignee"]) == (1, None)
    assert [e for e in events(client, org, ticket_id) if e["event_type"] == "assigned"] == []


def test_an_admin_escalating_notifies_the_other_admins_only(
    client: TestClient, tokens: AccessTokenService, urls: StackUrls, org: Org
) -> None:
    ticket_id = org.ticket_ids[0]
    second_admin = add_staff(client, tokens, org, "admin")
    expect(staff(client, org.agent, "POST", f"/tickets/{ticket_id}/assign",
                 {"assignee_id": "me"}, version=1), 200)  # fmt: skip
    escalated = expect(staff(client, org.admin, "POST", f"/tickets/{ticket_id}/escalate",
                             {"reason": "Legal asked"}, version=2), 200)  # fmt: skip
    assert notifications(urls, org, org.admin.user_id) == []
    assert [kind for kind, _ in notifications(urls, org, second_admin.user_id)] == [
        "ticket_escalated"
    ]
    # Escalation keeps the assignee (D-P4T3-3).
    assert escalated["assignee"]["id"] == str(org.agent.user_id)


def test_staff_replies_and_internal_notes(client: TestClient, urls: StackUrls, org: Org) -> None:
    ticket_id = org.ticket_ids[0]
    note = expect(
        client.post(f"{API}/tickets/{ticket_id}/messages",
                    json={"body": "Customer is on the legacy plan.", "visibility": "internal"},
                    headers=org.agent.headers),
        201,
    )  # fmt: skip
    assert note["visibility"] == "internal" and note["author"]["id"] == str(org.agent.user_id)
    assert ticket(client, org, ticket_id)["first_response_at"] is None  # a note is no response
    reply = expect(
        client.post(f"{API}/tickets/{ticket_id}/messages", json={"body": "We are checking."},
                    headers=org.agent.headers),
        201,
    )  # fmt: skip
    assert reply["visibility"] == "public"
    first_response = ticket(client, org, ticket_id)["first_response_at"]
    assert first_response
    expect(client.post(f"{API}/tickets/{ticket_id}/messages", json={"body": "More news."},
                       headers=org.agent.headers), 201)  # fmt: skip
    assert ticket(client, org, ticket_id)["first_response_at"] == first_response

    thread = expect(
        client.get(f"{API}/tickets/{ticket_id}/messages", headers=org.admin.headers), 200
    )
    assert [(m["author_type"], m["visibility"]) for m in thread["items"]] == [
        ("customer", "public"), ("agent", "internal"), ("agent", "public"), ("agent", "public"),
    ]  # fmt: skip
    customer_thread = portal_messages(client, org.customer, ticket_id)
    assert [m["author_type"] for m in customer_thread] == ["customer", "agent", "agent"]
    assert customer_thread[1]["author_name"] == "Sam Staff"
    assert "legacy plan" not in str(customer_thread)

    # Closed: notes still allowed, public replies not.
    move(client, org, ticket_id, "in_progress", "resolved", "closed")
    public = client.post(f"{API}/tickets/{ticket_id}/messages", json={"body": "Hello"},
                         headers=org.agent.headers)  # fmt: skip
    assert public.status_code == 409
    expect(client.post(f"{API}/tickets/{ticket_id}/messages",
                       json={"body": "Closed after refund.", "visibility": "internal"},
                       headers=org.agent.headers), 201)  # fmt: skip


def test_message_and_event_paging_is_oldest_first(client: TestClient, org: Org) -> None:
    ticket_id = org.ticket_ids[0]
    for n in range(3):
        expect(client.post(f"{API}/tickets/{ticket_id}/messages", json={"body": f"Update {n}"},
                           headers=org.agent.headers), 201)  # fmt: skip
    path = f"{API}/tickets/{ticket_id}/messages"
    first = expect(client.get(path, params={"limit": 2}, headers=org.agent.headers), 200)
    rest = expect(client.get(path, params={"limit": 2, "cursor": first["next_cursor"]},
                             headers=org.agent.headers), 200)  # fmt: skip
    bodies = [m["body"] for m in first["items"] + rest["items"]]
    assert bodies[1:] == ["Update 0", "Update 1", "Update 2"]
    assert rest["next_cursor"] is None


def test_staff_get_404_for_missing_tickets(client: TestClient, org: Org) -> None:
    missing = uuid.uuid4()
    for method, route, body, version in (
        ("GET", "", None, None),
        ("PATCH", "", {"priority": "high"}, 1),
        ("POST", "/status", {"status": "in_progress"}, 1),
        ("POST", "/assign", {"assignee_id": "me"}, 1),
        ("POST", "/escalate", {"reason": "x"}, 1),
        ("GET", "/messages", None, None),
        ("POST", "/messages", {"body": "x"}, None),
        ("GET", "/events", None, None),
    ):
        response = staff(
            client, org.admin, method, f"/tickets/{missing}{route}", body, version=version
        )
        assert response.status_code == 404, (method, route, response.text)
    for method, route, body in (
        ("GET", "", None),
        ("GET", "/messages", None),
        ("POST", "/messages", {"body": "x"}),
        ("POST", "/reopen", {"message": "x"}),
        ("POST", "/close", None),
    ):
        response = client.request(method, f"{API}/portal/tickets/{missing}{route}", json=body,
                                  headers=org.customer.headers)  # fmt: skip
        assert response.status_code == 404, (method, route)


# --------------------------------------------------------------------------- categories


def test_category_management(client: TestClient, org: Org) -> None:
    key = f"returns_{secrets.token_hex(3)}"
    created = expect(
        client.post(f"{API}/ticket-categories", json={"key": key, "name": "Returns"},
                    headers=org.admin.headers),
        201,
    )  # fmt: skip
    assert created["key"] == key and created["is_active"] is True
    duplicate = client.post(f"{API}/ticket-categories", json={"key": key, "name": "Again"},
                            headers=org.admin.headers)  # fmt: skip
    assert duplicate.status_code == 409
    # Agents read categories but do not manage them (settings.manage).
    assert client.post(f"{API}/ticket-categories", json={"key": "agent_made", "name": "X"},
                       headers=org.agent.headers).status_code == 403  # fmt: skip
    renamed = expect(
        client.patch(f"{API}/ticket-categories/{created['id']}",
                     json={"name": "Returns & exchanges", "is_active": False},
                     headers=org.admin.headers),
        200,
    )  # fmt: skip
    assert (renamed["key"], renamed["name"], renamed["is_active"]) == (
        key,
        "Returns & exchanges",
        False,
    )
    assert len(rows(client.get(f"{API}/ticket-categories", headers=org.agent.headers))) == 9
    assert client.patch(f"{API}/ticket-categories/{uuid.uuid4()}", json={"name": "X"},
                        headers=org.admin.headers).status_code == 404  # fmt: skip
