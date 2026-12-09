"""Workload, agent profiles and auto-assignment (P9-T3) end to end.

The choice itself is unit-tested in tests/test_assignment_rules.py; the role matrix and the
cross-organisation checks of the routes are in the security harness. Each test has its own
organisation (an admin, an agent, a customer and two unassigned tickets).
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
from tests.integration.identity import as_owner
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


@pytest.fixture
def org(client: TestClient, settings: Settings) -> Org:
    return build_org(client, AccessTokenService(settings), "assign")


def workload(client: TestClient, org: Org) -> dict[str, dict[str, Any]]:
    rows: Any = expect(client.get(f"{API}/workload", headers=org.admin.headers), 200)
    return {row["user_id"]: row for row in rows}


def set_profile(client: TestClient, org: Org, user_id: uuid.UUID, status: int = 200, **body: Any):  # type: ignore[no-untyped-def]
    values = {"max_open_tickets": 10, "is_available": True, "skills": []} | body
    return expect(
        client.put(f"{API}/agents/{user_id}/profile", json=values, headers=org.admin.headers),
        status,
    )


def new_ticket(client: TestClient, org: Org, category: uuid.UUID | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "subject": "Parcel arrived damaged",
        "description": "The box was crushed and the lamp inside is broken.",
    }
    if category:
        body["category_id"] = str(category)
    created = expect(
        client.post(f"{API}/portal/tickets", json=body, headers=org.customer.headers), 201
    )
    ticket: dict[str, Any] = expect(
        client.get(f"{API}/tickets/{created['id']}", headers=org.admin.headers), 200
    )
    return ticket


def assignee(ticket: dict[str, Any]) -> str | None:
    return ticket["assignee"]["id"] if ticket["assignee"] else None


def test_workload_defaults_profiles_and_audit(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    admin, agent = str(org.admin.user_id), str(org.agent.user_id)
    rows = workload(client, org)
    assert set(rows) == {admin, agent}  # active staff only, never customers
    assert rows[agent] | {"skills": []} == rows[agent]
    assert (rows[agent]["is_available"], rows[agent]["has_profile"]) == (True, False)
    assert (rows[admin]["is_available"], rows[admin]["max_open_tickets"]) == (False, 10)
    # Agents can see the inbox but not the workload; only users.manage sets profiles.
    expect(client.get(f"{API}/workload", headers=org.agent.headers), 403)

    category = sorted(org.category_ids, key=str)[0]
    row = set_profile(client, org, org.admin.user_id, max_open_tickets=3,
                      skills=[{"category_id": str(category), "proficiency": 5}])  # fmt: skip
    assert row["has_profile"] and row["is_available"] and row["max_open_tickets"] == 3
    assert row["skills"] == [{"category_id": str(category), "proficiency": 5}]
    # The set is replaced, not merged.
    assert set_profile(client, org, org.admin.user_id)["skills"] == []
    set_profile(client, org, org.admin.user_id, 422, skills=[{"category_id": str(uuid.uuid4())}])
    twice = [{"category_id": str(category)}] * 2
    set_profile(client, org, org.admin.user_id, 422, skills=twice)
    set_profile(client, org, org.admin.user_id, 422, max_open_tickets=0)
    set_profile(client, org, org.customer.user_id, 404)  # not staff
    set_profile(client, org, uuid.uuid4(), 404)
    with as_owner(urls, org.id) as conn:
        audited = conn.execute(
            "SELECT count(*) FROM audit_logs WHERE organization_id = %s "
            "AND action = 'agent_profile_updated'",
            (org.id,),
        ).fetchone()
    assert audited == (2,)


def test_auto_assignment_is_off_by_default_then_fair_skilled_and_capacity_bound(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    admin, agent = str(org.admin.user_id), str(org.agent.user_id)
    assert assignee(new_ticket(client, org)) is None  # off by default
    settings = f"{API}/assignment-settings"
    assert expect(client.get(settings, headers=org.admin.headers), 200) == {
        "auto_assign_enabled": False
    }
    expect(
        client.patch(settings, json={"auto_assign_enabled": True}, headers=org.admin.headers), 200
    )

    # Only the agent is available by default: everything goes to them.
    first = new_ticket(client, org)
    assert assignee(first) == agent
    # The admin opts in with a billing skill and room for two.
    billing = sorted(org.category_ids, key=str)[0]
    set_profile(client, org, org.admin.user_id, max_open_tickets=2,
                skills=[{"category_id": str(billing)}])  # fmt: skip

    # Without a category: least loaded first (the admin has 0, the agent 1).
    assert assignee(new_ticket(client, org)) == admin
    # Billing prefers the skilled admin although they are now as busy as the agent...
    assert assignee(new_ticket(client, org, billing)) == admin
    # ...until the admin is full: then anyone with room.
    assert assignee(new_ticket(client, org, billing)) == agent
    loads = workload(client, org)
    assert (loads[admin]["open_tickets"], loads[agent]["open_tickets"]) == (2, 2)

    # Nobody available: the ticket waits unassigned; manual assignment is unaffected.
    set_profile(client, org, org.agent.user_id, is_available=False)
    waiting = new_ticket(client, org)
    assert assignee(waiting) is None

    # The assignment is the system's, and the assignee is notified with no actor.
    with as_owner(urls, org.id) as conn:
        event = conn.execute(
            "SELECT actor_type, actor_user_id, metadata FROM ticket_events "
            "WHERE ticket_id = %s AND event_type = 'assigned'",
            (first["id"],),
        ).fetchone()
    assert event == ("system", None, {"auto": True})
    notes: Any = expect(client.get(f"{API}/notifications", headers=org.agent.headers), 200)
    note = next(n for n in notes["items"] if n["ticket_id"] == first["id"])
    assert note["type"] == "ticket_assigned" and note["actor"] is None
