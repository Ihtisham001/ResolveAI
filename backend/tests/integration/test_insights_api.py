"""Insights API (P10-T3) end to end: list, detail, status changes and the on-demand run.

The detectors are unit-tested in tests/test_insight_detectors.py and the nightly pipeline in
test_insights_pipeline.py; the role matrix and cross-organisation checks of these routes are in
the security harness. Each test has its own organisation. Insights come only from the detectors,
so the tests insert them directly (as the owner, scoped to the organisation).
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.ids import uuid7
from app.main import create_app
from app.modules.auth.tokens import AccessTokenService
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_owner, scalar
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
    return build_org(client, AccessTokenService(settings), "insights-api")


def insert_insight(
    urls: StackUrls,
    org: Org,
    *,
    current_end: date,
    score: float,
    category: uuid.UUID | None = None,
    status: str = "new",
    insight_type: str = "volume_spike",
) -> str:
    insight = uuid7()
    with as_owner(urls, org.id) as conn:
        conn.execute(
            "INSERT INTO business_insights (id, organization_id, insight_type, metric, scope_key, "
            "category_id, current_start, current_end, baseline_start, baseline_end, "
            "current_value, baseline_value, change_pct, score, evidence, narrative, "
            "detector_version, status) VALUES (%s, %s, %s, 'tickets_created', %s, %s, %s, %s, "
            "%s, %s, 40, 10, 300, %s, %s::jsonb, 'Tickets rose.', 'test', %s)",
            (insight, org.id, insight_type, str(category) if category else "all", category,
             current_end - timedelta(days=6), current_end, current_end - timedelta(days=34),
             current_end - timedelta(days=7), score, '{"test": "weekly_z"}', status),
        )  # fmt: skip
    return str(insight)


def listed(client: TestClient, org: Org, query: str = "") -> list[dict[str, Any]]:
    rows: Any = expect(client.get(f"{API}/insights{query}", headers=org.admin.headers), 200)
    return list(rows)


def set_status(client: TestClient, org: Org, insight: str, body: Any, code: int = 200) -> Any:
    return expect(
        client.post(f"{API}/insights/{insight}/status", json=body, headers=org.admin.headers),
        code,
    )


def audits(urls: StackUrls, org: Org) -> list[tuple[Any, ...]]:
    with as_owner(urls, org.id) as conn:
        return conn.execute(
            "SELECT entity_id, actor_user_id, metadata FROM audit_logs WHERE organization_id = %s "
            "AND action = 'insight_status_changed' ORDER BY created_at, id",
            (org.id,),
        ).fetchall()


def test_list_order_filter_scope_and_detail(client: TestClient, urls: StackUrls, org: Org) -> None:
    assert listed(client, org) == []
    category = sorted(org.category_ids, key=str)[0]
    with as_owner(urls, org.id) as conn:
        name = scalar(conn, "SELECT name FROM ticket_categories WHERE id = %s", (category,))
    older = insert_insight(urls, org, current_end=date(2026, 12, 2), score=9)
    low = insert_insight(urls, org, current_end=date(2026, 12, 9), score=3, status="dismissed")
    high = insert_insight(
        urls, org, current_end=date(2026, 12, 9), score=5, category=category,
        insight_type="sentiment_shift",
    )  # fmt: skip

    rows = listed(client, org)
    # Newest window first, then the stronger finding.
    assert [r["id"] for r in rows] == [high, low, older]
    assert all("evidence" not in r for r in rows)
    first = rows[0]
    assert first["scope"] == {"category_id": str(category), "category_name": name}
    assert rows[2]["scope"] == {"category_id": None, "category_name": None}
    assert first["current_period"] == {"start": "2026-12-03", "end": "2026-12-09"}
    assert first["baseline_period"] == {"start": "2026-11-05", "end": "2026-12-02"}
    assert (first["insight_type"], first["status"], first["narrative_source"]) == (
        "sentiment_shift", "new", "template",
    )  # fmt: skip
    assert (first["current_value"], first["baseline_value"], first["change_pct"]) == (40, 10, 300)

    assert [r["id"] for r in listed(client, org, "?status=dismissed")] == [low]
    assert [r["id"] for r in listed(client, org, "?status=new")] == [high, older]
    assert listed(client, org, "?status=acknowledged") == []
    expect(client.get(f"{API}/insights?status=open", headers=org.admin.headers), 422)

    detail = expect(client.get(f"{API}/insights/{high}", headers=org.admin.headers), 200)
    assert detail["evidence"] == {"test": "weekly_z"}
    assert {k: v for k, v in detail.items() if k != "evidence"} == first
    expect(client.get(f"{API}/insights/{uuid.uuid4()}", headers=org.admin.headers), 404)
    expect(client.get(f"{API}/insights/not-a-uuid", headers=org.admin.headers), 422)


def test_status_changes_are_audited_only_when_they_change(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    insight = insert_insight(urls, org, current_end=date(2026, 12, 9), score=4)
    before = expect(client.get(f"{API}/insights/{insight}", headers=org.admin.headers), 200)

    acknowledged = set_status(client, org, insight, {"status": "acknowledged"})
    assert acknowledged["status"] == "acknowledged"
    assert acknowledged["updated_at"] > before["updated_at"]
    assert acknowledged["evidence"] == before["evidence"]
    set_status(client, org, insight, {"status": "acknowledged"})  # no change: not audited
    assert set_status(client, org, insight, {"status": "dismissed"})["status"] == "dismissed"
    assert set_status(client, org, insight, {"status": "new"})["status"] == "new"  # reopened

    rows = audits(urls, org)
    assert [(r[0], r[1]) for r in rows] == [(uuid.UUID(insight), org.admin.user_id)] * 3
    assert [r[2] for r in rows] == [
        {"previous": "new", "status": "acknowledged"},
        {"previous": "acknowledged", "status": "dismissed"},
        {"previous": "dismissed", "status": "new"},
    ]

    set_status(client, org, insight, {"status": "resolved"}, 422)
    set_status(client, org, insight, {"status": "dismissed", "note": "x"}, 422)  # extra field
    set_status(client, org, insight, {}, 422)
    set_status(client, org, str(uuid.uuid4()), {"status": "dismissed"}, 404)
    assert len(audits(urls, org)) == 3


def test_run_rebuilds_metrics_then_waits_out_the_cooldown(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    with as_owner(urls, org.id) as conn:
        tz = str(scalar(conn, "SELECT timezone FROM organizations WHERE id = %s", (org.id,)))
    yesterday = datetime.now(ZoneInfo(tz)).date() - timedelta(days=1)
    # Move the organisation's two tickets to yesterday (local noon), so the run counts them.
    noon = datetime(yesterday.year, yesterday.month, yesterday.day, 12, tzinfo=ZoneInfo(tz))
    with as_owner(urls, org.id) as conn:
        conn.execute(
            "UPDATE tickets SET created_at = %s WHERE organization_id = %s",
            (noon.astimezone(UTC), org.id),
        )

    run = f"{API}/insights/run"
    first = expect(client.post(run, headers=org.admin.headers), 200)
    assert first["last_day"] == yesterday.isoformat()
    assert first["metric_rows"] >= 1
    assert first["insights_stored"] == 0  # no history to compare against
    with as_owner(urls, org.id) as conn:
        counted = conn.execute(
            "SELECT tickets_created FROM daily_ticket_metrics WHERE organization_id = %s "
            "AND metric_date = %s AND scope_key = 'all'",
            (org.id, yesterday),
        ).fetchone()
    assert counted == (2,)

    # A second run inside 10 minutes is refused, with how long to wait.
    second = client.post(run, headers=org.admin.headers)
    assert second.status_code == 429, second.text
    assert 1 <= int(second.headers["Retry-After"]) <= 600

    # Once the recorded run is older than the cooldown, it runs again (idempotently).
    with as_owner(urls, org.id) as conn:
        conn.execute(
            "UPDATE organizations SET settings = jsonb_set(settings, '{insights_last_run_at}', "
            "to_jsonb(%s::text)) WHERE id = %s",
            ((datetime.now(UTC) - timedelta(minutes=11)).isoformat(), org.id),
        )
    again = expect(client.post(run, headers=org.admin.headers), 200)
    assert again == first
