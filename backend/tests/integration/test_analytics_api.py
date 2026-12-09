"""Analytics API (P8-T2) end to end: periods, timezone, validation, CSV export and its audit event.

The figures themselves are proven against hand-computed fixtures in test_analytics_metrics.py; the
role matrix and cross-organisation checks of every route are in the security harness.
Each organisation from ``build_org`` has exactly two tickets, created now.
"""

import csv
import io
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.modules.analytics.router import _cell
from app.modules.auth.tokens import AccessTokenService
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app
from tests.integration.security.registry import NEW_TICKET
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
    return build_org(client, tokens, "an")


def get(client: TestClient, org: Org, path: str, status: int = 200) -> dict[str, Any]:
    return expect(client.get(f"{API}/analytics/{path}", headers=org.admin.headers), status)


def test_summary_counts_only_the_callers_tickets(
    client: TestClient, tokens: AccessTokenService, org: Org
) -> None:
    build_org(client, tokens, "an-other")  # two more tickets, in another organisation
    body = get(client, org, "summary")
    today = datetime.now(UTC).date()
    assert body["timezone"] == "UTC"
    assert body["period"]["last_day"] == today.isoformat()
    assert body["period"]["first_day"] == (today - timedelta(days=29)).isoformat()
    assert body["previous_period"]["last_day"] == (today - timedelta(days=30)).isoformat()
    assert body["current"]["total_tickets"] == 2 and body["current"]["open_tickets"] == 2
    assert body["current"]["unanswered_tickets"] == 2
    assert body["current"]["resolution_rate"] == {"numerator": 0, "denominator": 2, "value": 0.0}
    assert body["current"]["reopen_rate"]["value"] is None  # nothing resolved: no rate, not 0
    assert body["previous"]["total_tickets"] == 0
    # No SLA policy: unavailable, said so, never 0 % or 100 % (D-P8T1-5).
    assert body["sla"] == {
        "available": False,
        "reason": "No SLA policy has been set up for this organisation.",
        "first_response": None,
        "resolution": None,
    }


def test_trends_distribution_agents_and_sla(client: TestClient, org: Org) -> None:
    days = get(client, org, "trends")
    assert len(days["points"]) == 30 and sum(p["count"] for p in days["points"]) == 2
    assert days["points"][-1]["count"] == 2
    months = get(
        client, org, "trends?granularity=month&metric=resolved&from=2026-01-01&to=2026-03-31"
    )
    assert [p["bucket"] for p in months["points"]] == ["2026-01-01", "2026-02-01", "2026-03-01"]
    priority = get(client, org, "distribution?dimension=priority")
    assert priority["rows"] == [{"key": "medium", "label": "medium", "count": 2}]
    agents = get(client, org, "agents")
    assert {uuid.UUID(r["user_id"]) for r in agents["rows"]} == {
        org.admin.user_id,
        org.agent.user_id,
    }
    assert all(r["sla"]["available"] is False for r in agents["rows"])
    assert get(client, org, "sla")["sla"]["available"] is False
    filtered = get(client, org, f"summary?agent_id={org.agent.user_id}&priority=high")
    assert filtered["current"]["total_tickets"] == 0


def test_the_organisation_timezone_sets_the_days(
    client: TestClient, org: Org, urls: StackUrls
) -> None:
    with as_app(urls, org.id) as conn:
        conn.execute("UPDATE organizations SET timezone = 'Asia/Kolkata' WHERE id = %s", (org.id,))
    body = get(client, org, "summary?from=2026-03-01&to=2026-03-31")
    assert body["timezone"] == "Asia/Kolkata"
    assert body["period"]["start"].startswith("2026-02-28T18:30:00")
    assert body["period"]["end"].startswith("2026-03-31T18:30:00")


@pytest.mark.parametrize(
    "query",
    [
        "from=2026-03-02&to=2026-03-01",  # backwards
        "from=2025-01-01&to=2026-01-02",  # 367 days
        "priority=urgent",
        "dimension=colour",
        "from=yesterday",
    ],
)
def test_invalid_queries_are_422(client: TestClient, org: Org, query: str) -> None:
    path = "distribution" if "dimension" in query else "summary"
    get(client, org, f"{path}?{query}", 422)


def test_export_is_csv_audited_and_formula_safe(
    client: TestClient, org: Org, urls: StackUrls
) -> None:
    category = expect(
        client.post(
            f"{API}/ticket-categories",
            json={"key": "formula_probe", "name": '=HYPERLINK("http://x")'},
            headers=org.admin.headers,
        ),
        201,
    )["id"]
    expect(
        client.post(
            f"{API}/portal/tickets",
            json={**NEW_TICKET, "category_id": category},
            headers=org.customer.headers,
        ),
        201,
    )
    response = client.get(
        f"{API}/analytics/export?report=distribution&dimension=category", headers=org.admin.headers
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    today = datetime.now(UTC).date()
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment;") and f"-{today.isoformat()}.csv" in disposition
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0] == ["key", "label", "count"]
    assert ["formula_probe", '\'=HYPERLINK("http://x")', "1"] in rows

    summary = list(csv.reader(io.StringIO(
        client.get(f"{API}/analytics/export", headers=org.admin.headers).text
    )))  # fmt: skip
    assert summary[0] == ["metric", "current", "previous"]
    assert ["total_tickets", "3", "0"] in summary
    assert ["sla_first_response_compliance", "not configured", "not configured"] in summary
    assert ["sla_resolution_compliance", "not configured", "not configured"] in summary

    with as_app(urls, org.id) as conn:
        audited = conn.execute(
            "SELECT actor_user_id, metadata->>'report' FROM audit_logs "
            "WHERE action = 'analytics.exported' ORDER BY created_at"
        ).fetchall()
    assert [tuple(row) for row in audited] == [
        (org.admin.user_id, "distribution"),
        (org.admin.user_id, "summary"),
    ]


def test_csv_cells_that_start_a_formula_are_neutralised() -> None:
    assert [_cell(v) for v in ("=1+1", "+1", "-2", "@x", "\tx", "plain", -3, None, 0.5)] == [
        "'=1+1", "'+1", "'-2", "'@x", "'\tx", "plain", -3, "", 0.5,
    ]  # fmt: skip
