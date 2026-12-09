"""Nightly metrics and insight pipeline (P10-T1, P10-T2) against PostgreSQL.

One organisation (timezone Asia/Kolkata) gets 2 Payment tickets a day from 3 November, then 8 a
day from 3 December: a planted volume spike. The run on 10 December (local) rebuilds the metrics,
stores one insight per scope for the first window that shows it, and is idempotent. A second
organisation's data never appears. The detectors' arithmetic is unit-tested in
tests/test_insight_detectors.py.
"""

import itertools
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from app.core.database import Database
from app.core.ids import uuid7
from app.modules.insights.pipeline import run_for_organization, run_insights
from tests.integration.conftest import StackUrls
from tests.integration.identity import Org, as_app, as_owner, create_org
from tests.integration.security.registry import harness_model_id

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

NOW = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)  # 08:30 on 10 December in India
IST = timedelta(hours=5, minutes=30)
_REFERENCES = itertools.count(1)


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


def _local_noon(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 12, tzinfo=UTC) - IST


def _ticket(
    conn: Any, org: Org, created_at: datetime, category: uuid.UUID | None, **extra: Any
) -> uuid.UUID:
    ticket = uuid7()
    row = {"status": "open", "first_resolved_at": None, "resolved_at": None, **extra}
    if row["first_resolved_at"]:
        row["status"], row["resolved_at"] = "resolved", row["first_resolved_at"]
    conn.execute(
        "INSERT INTO tickets (id, organization_id, reference, customer_id, subject, description, "
        "priority, category_id, category_source, created_at, status, first_resolved_at, "
        "resolved_at) VALUES (%s, %s, %s, %s, 'S', 'D', 'medium', %s, %s, %s, %s, %s, %s)",
        (ticket, org.id, f"IN-{next(_REFERENCES):06d}", org.customer_id, category,
         "agent" if category else None, created_at, row["status"], row["first_resolved_at"],
         row["resolved_at"]),
    )  # fmt: skip
    return ticket


def _sentiment(conn: Any, org: Org, ticket: uuid.UUID, label: str, at: datetime) -> None:
    model = harness_model_id()
    conn.execute(
        "INSERT INTO ticket_ai_analyses (id, organization_id, ticket_id, reason, status, "
        "category_label, category_confidence, category_top_k, needs_review, classifier_model_id, "
        "sentiment_label, sentiment_score, sentiment_confidence, sentiment_model_id, latency_ms, "
        "created_at) VALUES (%s, %s, %s, 'created', 'success', 'payment_issues', 0.9, "
        "'[]'::jsonb, false, %s, %s, 0, 0.8, %s, 3, %s)",
        (uuid7(), org.id, ticket, model, label, model, at),
    )


@pytest.fixture(scope="module")
def orgs(urls: StackUrls, migrated: None) -> tuple[Org, Org, uuid.UUID]:
    a, b = create_org(urls, "insights"), create_org(urls, "insights-other")
    pay = uuid7()
    with as_owner(urls, a.id) as conn:
        conn.execute("UPDATE organizations SET timezone = 'Asia/Kolkata' WHERE id = %s", (a.id,))
    with as_app(urls, a.id) as conn:
        conn.execute(
            "INSERT INTO ticket_categories (id, organization_id, key, name, ml_label) "
            "VALUES (%s, %s, 'payment_issues', 'Payment Issues', 'payment_issues')",
            (pay, a.id),
        )
        day = date(2026, 11, 3)
        while day <= date(2026, 12, 9):
            for _ in range(8 if day >= date(2026, 12, 3) else 2):
                _ticket(conn, a, _local_noon(day), pay)
            day += timedelta(days=1)
        # 9 December (local): an uncategorised ticket created at 00:30 local (8 December UTC),
        # three resolutions (1, 2 and 6 hours), an escalation and sentiment (latest wins).
        _ticket(conn, a, datetime(2026, 12, 8, 19, 0, tzinfo=UTC), None)
        noon = _local_noon(date(2026, 12, 9))
        for hours in (1, 2, 6):
            _ticket(conn, a, noon - timedelta(hours=hours), pay, first_resolved_at=noon)
        angry = _ticket(conn, a, noon, pay)
        calm = _ticket(conn, a, noon, pay)
        _sentiment(conn, a, angry, "negative", noon)
        _sentiment(conn, a, calm, "negative", noon)
        _sentiment(conn, a, calm, "positive", noon + timedelta(minutes=5))
        conn.execute(
            "INSERT INTO ticket_events (id, organization_id, ticket_id, actor_user_id, actor_type, "
            "event_type, created_at) VALUES (%s, %s, %s, %s, 'user', 'escalated', %s)",
            (uuid7(), a.id, angry, a.admin_id, noon),
        )
        # 10 December 01:30 local: today, not complete, not counted.
        _ticket(conn, a, datetime(2026, 12, 9, 20, 0, tzinfo=UTC), pay)
    with as_app(urls, b.id) as conn:
        for _ in range(50):
            _ticket(conn, b, _local_noon(date(2026, 12, 9)), None)
    return a, b, pay


def _metrics(urls: StackUrls, org: Org) -> dict[tuple[date, str], tuple[Any, ...]]:
    with as_app(urls, org.id) as conn:
        rows = conn.execute(
            "SELECT metric_date, scope_key, tickets_created, tickets_resolved, "
            "median_resolution_seconds, analysed, negative, escalations "
            "FROM daily_ticket_metrics WHERE organization_id = %s",
            (org.id,),
        ).fetchall()
    return {(r[0], r[1]): tuple(r[2:]) for r in rows}


def _insights(urls: StackUrls, org: Org) -> list[tuple[Any, ...]]:
    with as_app(urls, org.id) as conn:
        return conn.execute(
            "SELECT insight_type, scope_key, current_start, current_end, current_value, "
            "baseline_value, status, narrative, evidence FROM business_insights "
            "WHERE organization_id = %s ORDER BY scope_key <> 'all', scope_key",
            (org.id,),
        ).fetchall()


async def test_rebuild_detect_idempotent_and_isolated(
    urls: StackUrls, database: Database, orgs: tuple[Org, Org, uuid.UUID]
) -> None:
    a, b, pay = orgs
    summary = await run_for_organization(database.sessionmaker, a.id, clock=lambda: NOW)
    assert summary.last_day == date(2026, 12, 9)

    metrics = _metrics(urls, a)
    assert min(day for day, _ in metrics) == date(2026, 11, 3)  # the rebuilt range starts there
    assert max(day for day, _ in metrics) == date(2026, 12, 9)  # today is not complete
    # 9 December: 8 + 3 resolved + 2 analysed Payment tickets; "all" adds the uncategorised one.
    assert metrics[(date(2026, 12, 9), str(pay))] == (13, 3, 7200.0, 2, 1, 1)
    assert metrics[(date(2026, 12, 9), "all")] == (14, 3, 7200.0, 2, 1, 1)
    assert metrics[(date(2026, 11, 20), "all")] == (2, 0, None, 0, 0, 0)

    insights = _insights(urls, a)
    # One episode per scope: first seen on the window 1 to 7 December (the 3 to 9 December
    # window overlaps it); 7 December's window has no full baseline of history yet.
    assert [(i[0], i[1], i[2], i[3]) for i in insights] == [
        ("volume_spike", "all", date(2026, 12, 1), date(2026, 12, 7)),
        ("volume_spike", str(pay), date(2026, 12, 1), date(2026, 12, 7)),
    ]
    pay_insight = insights[1]
    assert (pay_insight[4], pay_insight[5]) == (44.0, 14.0)  # 2 x 2 + 5 x 8 against 14 a week
    assert pay_insight[7].startswith(
        "Payment Issues tickets rose to 44 in the 7 days to 2026-12-07"
    )
    evidence = pay_insight[8]
    assert evidence["baseline_weekly_counts"] == [14, 14, 14, 14]
    assert evidence["tickets"] == {
        "created_from": "2026-12-01",
        "created_to": "2026-12-07",
        "category": str(pay),
    }

    # Idempotent: the same run again changes nothing and keeps a status set in between.
    with as_app(urls, a.id) as conn:
        conn.execute("UPDATE business_insights SET status = 'acknowledged' WHERE scope_key = 'all'")
    await run_for_organization(database.sessionmaker, a.id, clock=lambda: NOW)
    assert _metrics(urls, a) == metrics
    again = _insights(urls, a)
    assert [i[:6] for i in again] == [i[:6] for i in insights]
    assert [i[6] for i in again] == ["acknowledged", "new"]

    # The other organisation: its own metrics only, and no insight (no history to compare with).
    await run_for_organization(database.sessionmaker, b.id, clock=lambda: NOW)
    assert _metrics(urls, b) == {(date(2026, 12, 9), "all"): (50, 0, None, 0, 0, 0)}
    assert _insights(urls, b) == []
    with as_app(urls, b.id) as conn:
        assert conn.execute(
            "SELECT count(*) FROM daily_ticket_metrics WHERE organization_id = %s", (a.id,)
        ).fetchone() == (0,)


@pytest.fixture
def ctx(database: Database) -> dict[str, Any]:
    return {"db": database}


async def test_cron_runs_every_organisation(
    urls: StackUrls, ctx: dict[str, Any], orgs: tuple[Org, Org, uuid.UUID]
) -> None:
    """The SECURITY DEFINER listing works for the app role; the cron runs at the real time."""
    stored = await run_insights(ctx)
    assert stored >= 0
    with as_app(urls, None) as conn:
        listed = {
            row[0] for row in conn.execute("SELECT organization_id FROM insight_organizations()")
        }
    assert {orgs[0].id, orgs[1].id} <= listed
