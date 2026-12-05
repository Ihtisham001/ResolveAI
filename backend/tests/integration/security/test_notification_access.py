"""P4-T4 notifications are personal (FR-2.13, SECURITY_DESIGN.md §6).

RLS keeps notifications inside their organisation (the cross-organisation tests cover that); the
service's filter on the caller's user id keeps them with their recipient. These tests are that
filter's detectors: a colleague in the same organisation never sees, counts or reads them.
"""

import uuid

from fastapi.testclient import TestClient

from tests.integration.security.world import API, World, expect


def test_a_colleague_never_sees_or_counts_your_notifications(
    client: TestClient, world: World
) -> None:
    org = world.b
    for role, other in (("admin", "agent"), ("agent", "admin")):
        headers = org.principals[role].headers
        listed = expect(client.get(f"{API}/notifications", headers=headers), 200)
        ids = {uuid.UUID(item["id"]) for item in listed["items"]}
        assert ids == org.notification_ids[role]  # positive control: exactly one's own
        assert not ids & org.notification_ids[other]
        unread = expect(client.get(f"{API}/notifications?unread=true", headers=headers), 200)
        assert not {uuid.UUID(item["id"]) for item in unread["items"]} & org.notification_ids[other]


def test_marking_a_colleagues_notification_read_changes_nothing(
    client: TestClient, world: World
) -> None:
    org = world.b
    agents = sorted(str(i) for i in org.notification_ids["agent"])
    response = client.post(
        f"{API}/notifications/read", json={"ids": agents}, headers=org.admin.headers
    )
    assert response.status_code == 200, response.text
    listed = expect(client.get(f"{API}/notifications", headers=org.agent.headers), 200)
    assert [item["read_at"] for item in listed["items"]] == [None, None]
