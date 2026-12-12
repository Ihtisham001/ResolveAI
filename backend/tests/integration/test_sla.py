"""SLA policies, ticket due times, inbox order and views, and the sweep (P9-T1, P9-T2) end to end.

The arithmetic is proven with a frozen clock in tests/test_sla_rules.py; the role matrix and the
cross-organisation checks of the policy routes are in the security harness. Each test has its own
organisation, so its policies apply to its tickets only.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.database import Database
from app.main import create_app
from app.modules.auth.tokens import AccessTokenService
from app.modules.sla import jobs
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_owner
from tests.integration.security.world import API, Org, build_org, create_ticket, expect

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
    return build_org(client, tokens, "sla")


def add_policy(client: TestClient, org: Org, status: int = 201, **values: Any) -> dict[str, Any]:
    body = {"name": "Standard", "priority": "medium", "first_response_minutes": 60,
            "resolution_minutes": 480} | values  # fmt: skip
    return expect(client.post(f"{API}/sla-policies", json=body, headers=org.admin.headers), status)


def ticket(client: TestClient, org: Org, ticket_id: uuid.UUID) -> dict[str, Any]:
    return expect(client.get(f"{API}/tickets/{ticket_id}", headers=org.admin.headers), 200)


def patch(client: TestClient, org: Org, ticket_id: uuid.UUID, **changes: Any) -> dict[str, Any]:
    version = ticket(client, org, ticket_id)["version"]
    return expect(
        client.patch(
            f"{API}/tickets/{ticket_id}",
            json=changes,
            headers=org.admin.headers | {"If-Match": f'"{version}"'},
        ),
        200,
    )


def at(value: str) -> datetime:
    return datetime.fromisoformat(value)


def test_policies_are_validated_unique_and_audited(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    policy = add_policy(client, org)
    assert policy["is_active"] and policy["category_id"] is None
    # One active policy per priority and category.
    add_policy(client, org, 409, name="Another")
    # Resolution must take longer than the first response.
    add_policy(client, org, 422, priority="low", first_response_minutes=60, resolution_minutes=60)
    # Another organisation's (or an unknown) category is refused.
    add_policy(client, org, 422, priority="low", category_id=str(uuid.uuid4()))
    path = f"{API}/sla-policies/{policy['id']}"
    expect(client.patch(path, json={"resolution_minutes": 30}, headers=org.admin.headers), 422)
    expect(client.patch(path, json={}, headers=org.admin.headers), 422)
    expect(client.patch(f"{API}/sla-policies/{uuid.uuid4()}", json={"name": "X"},
                        headers=org.admin.headers), 404)  # fmt: skip
    off = expect(client.patch(path, json={"is_active": False}, headers=org.admin.headers), 200)
    assert off["is_active"] is False
    add_policy(client, org, name="Replacement")  # the slot is free once deactivated
    # Agents read the policies (to see targets); only admins change them.
    listed: Any = expect(client.get(f"{API}/sla-policies", headers=org.agent.headers), 200)
    assert [p["name"] for p in listed] == ["Replacement", "Standard"]  # active first
    with as_owner(urls, org.id) as conn:
        changes = conn.execute(
            "SELECT metadata ->> 'change' FROM audit_logs WHERE organization_id = %s "
            "AND action = 'sla_policy_updated' ORDER BY created_at, id",
            (org.id,),
        ).fetchall()
    assert [c for (c,) in changes] == ["created", "updated", "created"]
    # Most urgent priority first, not alphabetical (critical, high, low, medium).
    for priority in ("low", "critical", "high"):
        add_policy(client, org, name=f"Order {priority}", priority=priority)
    listed = expect(client.get(f"{API}/sla-policies", headers=org.admin.headers), 200)
    assert [p["priority"] for p in listed if p["is_active"]] == [
        "critical", "high", "medium", "low",
    ]  # fmt: skip


def test_due_times_are_set_on_creation_and_follow_priority_and_category(
    client: TestClient, org: Org
) -> None:
    unmatched = create_ticket(client, org)
    assert ticket(client, org, unmatched)["sla"] is None  # no policy yet: no SLA

    add_policy(client, org)  # medium: 1 h / 8 h
    add_policy(client, org, name="Urgent", priority="high", first_response_minutes=15,
               resolution_minutes=120)  # fmt: skip
    category = sorted(org.category_ids, key=str)[0]
    add_policy(client, org, name="Urgent billing", priority="high", category_id=str(category),
               first_response_minutes=5, resolution_minutes=60)  # fmt: skip

    ticket_id = create_ticket(client, org)
    body = ticket(client, org, ticket_id)
    created = at(body["created_at"])
    assert body["sla"]["first_response"]["state"] == "on_track"
    assert at(body["sla"]["first_response"]["due_at"]) == created + timedelta(hours=1)
    assert at(body["sla"]["resolution"]["due_at"]) == created + timedelta(hours=8)

    # A priority change recomputes from the creation time, not from the change.
    body = patch(client, org, ticket_id, priority="high")
    assert at(body["sla"]["first_response"]["due_at"]) == created + timedelta(minutes=15)
    assert at(body["sla"]["resolution"]["due_at"]) == created + timedelta(hours=2)
    # The category-specific policy wins over the priority-only one.
    body = patch(client, org, ticket_id, category_id=str(category))
    assert at(body["sla"]["first_response"]["due_at"]) == created + timedelta(minutes=5)
    # A priority with no policy clears the SLA.
    body = patch(client, org, ticket_id, priority="low")
    assert body["sla"] is None

    # Changing a policy does not move existing due times (PRD US-M2).
    medium = create_ticket(client, org)
    before = ticket(client, org, medium)["sla"]
    policies: Any = expect(client.get(f"{API}/sla-policies", headers=org.admin.headers), 200)
    standard = next(p for p in policies if p["name"] == "Standard")
    expect(
        client.patch(f"{API}/sla-policies/{standard['id']}", json={"first_response_minutes": 30},
                     headers=org.admin.headers),
        200,
    )  # fmt: skip
    assert ticket(client, org, medium)["sla"] == before


def shift(urls: StackUrls, org: Org, ticket_id: uuid.UUID, *, age: timedelta) -> None:
    """Make the ticket ``age`` old (its due times move with its creation)."""
    with as_owner(urls, org.id) as conn:
        conn.execute(
            "UPDATE tickets SET created_at = created_at - %s, "
            "first_response_due_at = first_response_due_at - %s, "
            "resolution_due_at = resolution_due_at - %s WHERE id = %s",
            (age, age, age, ticket_id),
        )


def test_inbox_sorts_by_due_time_and_filters_at_risk_and_breached(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    add_policy(client, org)  # 1 h first response
    breached, at_risk, on_track = (create_ticket(client, org) for _ in range(3))
    shift(urls, org, breached, age=timedelta(minutes=70))
    shift(urls, org, at_risk, age=timedelta(minutes=50))

    def listed(**params: Any) -> list[str]:
        ids: list[str] = []
        cursor = None
        while True:
            query = {"limit": 2, **params} | ({"cursor": cursor} if cursor else {})
            page = expect(
                client.get(f"{API}/tickets", params=query, headers=org.admin.headers), 200
            )
            ids += [item["id"] for item in page["items"]]
            cursor = page["next_cursor"]
            if not cursor:
                return ids

    expected = [str(breached), str(at_risk), str(on_track)]
    # Soonest due first, paged by cursor; tickets with no SLA (build_org's two) come last.
    assert listed(sort="sla_due")[:3] == expected
    assert set(listed(sort="sla_due")[3:]) == {str(t) for t in org.ticket_ids}
    assert listed(sort="-sla_due")[-3:] == expected[::-1]
    assert listed(sla="breached") == [str(breached)]
    assert listed(sla="at_risk") == [str(at_risk)]
    states = {
        item["id"]: item["sla"] and item["sla"]["first_response"]["state"]
        for item in expect(client.get(f"{API}/tickets", headers=org.admin.headers), 200)["items"]
    }
    assert states[str(breached)] == "breached" and states[str(at_risk)] == "at_risk"
    assert states[str(on_track)] == "on_track"


def move(client: TestClient, org: Org, ticket_id: uuid.UUID, *statuses: str) -> None:
    for target in statuses:
        version = ticket(client, org, ticket_id)["version"]
        expect(
            client.post(f"{API}/tickets/{ticket_id}/status", json={"status": target},
                        headers=org.admin.headers | {"If-Match": f'"{version}"'}),
            200,
        )  # fmt: skip


def test_targets_met_late_are_settled_and_reopened_work_sorts_before_finished(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    add_policy(client, org)  # medium: 1 h / 8 h
    late, finished, reopened = (create_ticket(client, org) for _ in range(3))
    for ticket_id in (late, finished, reopened):
        shift(urls, org, ticket_id, age=timedelta(minutes=70))  # first response now overdue

    # A late first response is "breached" with the time it was met: settled, not running.
    for answered in (late, reopened):
        expect(
            client.post(f"{API}/tickets/{answered}/messages",
                        json={"body": "Looking into it.", "visibility": "public"},
                        headers=org.agent.headers),
            201,
        )  # fmt: skip
    sla = ticket(client, org, late)["sla"]
    assert sla["first_response"]["state"] == "breached"
    assert sla["first_response"]["met_at"] is not None
    assert sla["resolution"]["state"] == "on_track" and sla["resolution"]["met_at"] is None

    # A pending target has no met_at, whatever its state.
    pending = ticket(client, org, finished)["sla"]
    assert pending["first_response"]["state"] == "breached"
    assert pending["first_response"]["met_at"] is None

    move(client, org, finished, "in_progress", "resolved")
    move(client, org, reopened, "in_progress", "resolved")
    expect(
        client.post(f"{API}/portal/tickets/{reopened}/reopen", json={"message": "Still broken."},
                    headers=org.customer.headers),
        200,
    )  # fmt: skip
    body = ticket(client, org, reopened)
    assert body["status"] == "open"
    assert body["sla"]["resolution"]["state"] == "met" and body["sla"]["resolution"]["met_at"]
    # Nothing is pending on the reopened ticket, so it is not "breaching" now ...
    page = expect(
        client.get(f"{API}/tickets", params={"sla": "breached"}, headers=org.admin.headers), 200
    )
    assert str(reopened) not in {item["id"] for item in page["items"]}

    # ... and "SLA due soonest" lists pending targets, then active tickets with nothing
    # pending (the reopened one, build_org's tickets without SLA), then finished tickets: the
    # resolved one never got a first response, yet runs no clock (migration 0018).
    ids: list[str] = []
    cursor = None
    while True:
        query: dict[str, Any] = {"sort": "sla_due", "limit": 2} | (
            {"cursor": cursor} if cursor else {}
        )
        page = expect(client.get(f"{API}/tickets", params=query, headers=org.admin.headers), 200)
        ids += [item["id"] for item in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert ids[0] == str(late)
    assert set(ids[1:-1]) == {str(reopened)} | {str(t) for t in org.ticket_ids}
    assert ids[-1] == str(finished)


def events_and_notifications(
    urls: StackUrls, org: Org, ticket_id: uuid.UUID
) -> tuple[list[tuple[str, str]], list[tuple[str, uuid.UUID]]]:
    with as_owner(urls, org.id) as conn:
        events = conn.execute(
            "SELECT event_type, metadata ->> 'target' FROM ticket_events "
            "WHERE ticket_id = %s AND event_type LIKE 'sla_%%' ORDER BY created_at, id",
            (ticket_id,),
        ).fetchall()
        notes = conn.execute(
            "SELECT type, user_id FROM notifications WHERE organization_id = %s "
            "AND type LIKE 'sla_%%' AND payload ->> 'ticket_id' = %s ORDER BY created_at, id",
            (org.id, str(ticket_id)),
        ).fetchall()
    return [tuple(e) for e in events], [tuple(n) for n in notes]


@pytest.mark.anyio
async def test_sweep_alerts_once_per_target_and_reaches_the_right_people(
    client: TestClient,
    urls: StackUrls,
    org: Org,
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jobs, "SWEEP_LIMIT", 1000)
    add_policy(client, org)
    unassigned, assigned, answered = (create_ticket(client, org) for _ in range(3))
    version = ticket(client, org, assigned)["version"]
    expect(
        client.post(
            f"{API}/tickets/{assigned}/assign",
            json={"assignee_id": str(org.agent.user_id)},
            headers=org.admin.headers | {"If-Match": f'"{version}"'},
        ),
        200,
    )
    expect(
        client.post(f"{API}/tickets/{answered}/messages", json={"body": "On it."},
                    headers=org.admin.headers),
        201,
    )  # fmt: skip
    for ticket_id in (unassigned, assigned, answered):
        shift(urls, org, ticket_id, age=timedelta(minutes=50))  # first response at 83 %

    await jobs.sweep_sla({"db": database})
    await jobs.sweep_sla({"db": database})  # nothing new the second time

    admin, agent = org.admin.user_id, org.agent.user_id
    assert events_and_notifications(urls, org, unassigned) == (
        [("sla_at_risk", "first_response")],
        [("sla_at_risk", admin)],  # unassigned: every active admin
    )
    assert events_and_notifications(urls, org, assigned) == (
        [("sla_at_risk", "first_response")],
        [("sla_at_risk", agent)],  # the assignee
    )
    assert events_and_notifications(urls, org, answered) == ([], [])  # first response met

    shift(urls, org, unassigned, age=timedelta(minutes=15))  # now 65 minutes: overdue
    await jobs.sweep_sla({"db": database})
    events, notes = events_and_notifications(urls, org, unassigned)
    assert events == [("sla_at_risk", "first_response"), ("sla_breached", "first_response")]
    assert notes == [("sla_at_risk", admin), ("sla_breached", admin)]
    # The agent sees the alert in the notification API like any other.
    inbox = expect(client.get(f"{API}/notifications", headers=org.agent.headers), 200)
    assert any(
        n["type"] == "sla_at_risk" and n["ticket_id"] == str(assigned) and n["actor"] is None
        for n in inbox["items"]
    )


def test_compliance_counts_targets_due_in_the_period_whose_outcome_is_known(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    """Hand-computed (D-P9T2-2). Five tickets with explicit milestones, ``base`` two days ago:

    ====== ============================ ============================== ===================
    ticket first response (due +1 h)    resolution (due +8 h)          counts
    ====== ============================ ============================== ===================
    A      answered +30 min: met        resolved +5 h: met             FR met, RES met
    B      answered +2 h: late          resolved +10 h: late           FR due, RES due
    C      unanswered, overdue          unresolved, overdue            FR due, RES due
    D      due in the future            due in the future              neither (running)
    E      closed +30 min unanswered    closed +30 min: met            FR n/a, RES met
    ====== ============================ ============================== ===================

    First response 1 of 3; resolution 2 of 4. build_org's two tickets predate the policy.
    """
    add_policy(client, org)
    a, b, c, d, e = (create_ticket(client, org) for _ in range(5))
    base = datetime.now(UTC) - timedelta(days=2)
    hour = timedelta(hours=1)
    rows = {
        a: ("resolved", base + hour / 2, base + 5 * hour, None),
        b: ("resolved", base + 2 * hour, base + 10 * hour, None),
        c: ("open", None, None, None),
        e: ("closed", None, None, base + hour / 2),
    }
    with as_owner(urls, org.id) as conn:
        for ticket_id, (status, answered, resolved, closed) in rows.items():
            conn.execute(
                "UPDATE tickets SET created_at = %s, status = %s, first_response_at = %s, "
                "first_resolved_at = %s, resolved_at = %s, closed_at = %s, "
                "first_response_due_at = %s, resolution_due_at = %s WHERE id = %s",
                (base, status, answered, resolved, resolved, closed, base + hour,
                 base + 8 * hour, ticket_id),
            )  # fmt: skip
    del d  # created now: both targets still running
    sla = expect(client.get(f"{API}/analytics/sla", headers=org.admin.headers), 200)["sla"]
    assert sla["available"] is True
    assert sla["first_response"] == {"numerator": 1, "denominator": 3, "value": 1 / 3}
    assert sla["resolution"] == {"numerator": 2, "denominator": 4, "value": 0.5}
    summary = expect(client.get(f"{API}/analytics/summary", headers=org.admin.headers), 200)
    assert summary["sla"] == sla
    assert summary["previous_sla"]["first_response"]["denominator"] == 0  # nothing due then
    agents = expect(client.get(f"{API}/analytics/agents", headers=org.admin.headers), 200)
    assert all(row["sla"]["available"] for row in agents["rows"])  # none assigned: 0 of 0
