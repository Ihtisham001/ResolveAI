"""Analytics metric layer (P8-T1) against hand-computed fixtures (Phase 8 DoD).

Organisation A has eight tickets with exact times around the period P = [1 Mar, 11 Mar 2026) UTC;
every expected value below is worked out by hand from the table in ``world`` (seconds in
comments). Organisation B has one ticket inside P that must never appear in A's figures.
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.database import Database
from app.core.ids import uuid7
from app.core.tenancy import TenantContext, bind_tenant
from app.modules.analytics.metrics import (
    SLA_NOT_CONFIGURED,
    AnalyticsQueries,
    Csat,
    Duration,
    Filters,
    Period,
    Rate,
    period_for_dates,
)
from tests.integration.conftest import StackUrls
from tests.integration.identity import FAKE_ARGON2ID, Org, as_app, create_org, system_role

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

S = datetime(2026, 3, 1, tzinfo=UTC)
P = Period(S, S + timedelta(days=10))
H, D = timedelta(hours=1), timedelta(days=1)


@dataclass(frozen=True)
class World:
    a: Org
    b: Org
    agent_id: uuid.UUID
    categories: dict[str, uuid.UUID]


def _ticket(conn: object, org: Org, n: int, **values: object) -> uuid.UUID:
    ticket = uuid7()
    row = {
        "status": "open", "priority": "medium", "category_id": None, "assignee_id": None,
        "first_response_at": None, "first_resolved_at": None, "resolved_at": None,
        "closed_at": None, "reopen_count": 0, "escalated": False, **values,
    }  # fmt: skip
    row["category_source"] = "agent" if row["category_id"] else None
    columns = ", ".join(row)
    marks = ", ".join(["%s"] * len(row))
    conn.execute(  # type: ignore[attr-defined]
        f"INSERT INTO tickets (id, organization_id, reference, customer_id, subject, description, "
        f"{columns}) VALUES (%s, %s, %s, %s, 'Subject', 'Description', {marks})",
        (ticket, org.id, f"AN-{n:06d}", org.customer_id, *row.values()),
    )
    return ticket


def _escalated(conn: object, org: Org, ticket: uuid.UUID, at: datetime) -> None:
    conn.execute(  # type: ignore[attr-defined]
        "INSERT INTO ticket_events (id, organization_id, ticket_id, actor_user_id, actor_type, "
        "event_type, created_at) VALUES (%s, %s, %s, %s, 'user', 'escalated', %s)",
        (uuid7(), org.id, ticket, org.admin_id, at),
    )


def _rating(conn: object, org: Org, ticket: uuid.UUID, rating: int, at: datetime) -> None:
    conn.execute(  # type: ignore[attr-defined]
        "INSERT INTO customer_feedback (id, organization_id, ticket_id, customer_id, rating, "
        "created_at) VALUES (%s, %s, %s, %s, %s, %s)",
        (uuid7(), org.id, ticket, org.customer_id, rating, at),
    )


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
def world(urls: StackUrls, migrated: None) -> World:
    a, b = create_org(urls, "analytics"), create_org(urls, "other")
    agent = uuid7()
    with as_app(urls, a.id) as conn:
        conn.execute(
            "INSERT INTO users (id, organization_id, email, password_hash, full_name, role_id) "
            "VALUES (%s, %s, %s, %s, 'Gil Agent', %s)",
            (agent, a.id, f"gil@{a.slug}.test", FAKE_ARGON2ID, system_role(conn, "agent")),
        )
        cats = {key: uuid7() for key in ("payment_issues", "delivery_issues", "product_complaints")}
        for key, category in cats.items():
            conn.execute(
                "INSERT INTO ticket_categories (id, organization_id, key, name, ml_label) "
                "VALUES (%s, %s, %s, %s, %s)",
                (category, a.id, key, key.replace("_", " ").title(), key),
            )
        pay, dlv, prd = cats["payment_issues"], cats["delivery_issues"], cats["product_complaints"]
        # T1: FRT 2 h (7200), resolution 10 h (36000), closed, rated 5 in P.
        t1 = _ticket(conn, a, 1, created_at=S + H, priority="high", category_id=pay,
                     assignee_id=agent, first_response_at=S + 3 * H,
                     first_resolved_at=S + 11 * H, resolved_at=S + 11 * H, status="closed",
                     closed_at=S + 20 * H)  # fmt: skip
        _rating(conn, a, t1, 5, S + 12 * H)
        # T2: FRT 4 h (14400), resolution 28 h (100800), reopened once, rated 2 in P.
        t2 = _ticket(conn, a, 2, created_at=S + 2 * D, category_id=dlv, assignee_id=a.admin_id,
                     first_response_at=S + 2 * D + 4 * H, first_resolved_at=S + 2 * D + 28 * H,
                     resolved_at=S + 5 * D, status="resolved", reopen_count=1)  # fmt: skip
        _rating(conn, a, t2, 2, S + 6 * D)
        # T3: FRT 1 h (3600), escalated in P, still escalated.
        t3 = _ticket(conn, a, 3, created_at=S + 3 * D, priority="low", assignee_id=agent,
                     first_response_at=S + 3 * D + H, status="escalated",
                     escalated=True)  # fmt: skip
        _escalated(conn, a, t3, S + 3 * D + 2 * H)
        # T4: never answered, open.
        _ticket(conn, a, 4, created_at=S + 5 * D, priority="critical", category_id=pay)
        # T5: created 1 h before the end; answered (2 h, 7200) and resolved after the end.
        _ticket(conn, a, 5, created_at=S + 9 * D + 23 * H, category_id=dlv, assignee_id=agent,
                first_response_at=S + 10 * D + H, first_resolved_at=S + 10 * D + 5 * H,
                resolved_at=S + 10 * D + 5 * H, status="resolved")  # fmt: skip
        # T6: created in the previous period, resolved in P after 3 days (259200), rated 4 in P.
        t6 = _ticket(conn, a, 6, created_at=S - 2 * D, category_id=dlv, assignee_id=agent,
                     first_response_at=S - D, first_resolved_at=S + D, resolved_at=S + D,
                     status="resolved")  # fmt: skip
        _rating(conn, a, t6, 4, S + D + H)
        # T7: entirely in the previous period: escalated, resolved, closed, rated 1.
        t7 = _ticket(conn, a, 7, created_at=S - 5 * D, priority="high", category_id=pay,
                     assignee_id=a.admin_id, first_response_at=S - 5 * D + H,
                     first_resolved_at=S - D, resolved_at=S - D, status="closed",
                     closed_at=S - D + H, escalated=True)  # fmt: skip
        _escalated(conn, a, t7, S - 4 * D)
        _rating(conn, a, t7, 1, S - D + 2 * H)
        # T8: FRT 30 min (1800), closed without being resolved.
        _ticket(conn, a, 8, created_at=S + 4 * D, category_id=prd, assignee_id=agent,
                first_response_at=S + 4 * D + H / 2, status="closed",
                closed_at=S + 4 * D + 5 * H)  # fmt: skip
    with as_app(urls, b.id) as conn:
        other = _ticket(conn, b, 1, created_at=S + D, first_response_at=S + D + H,
                        first_resolved_at=S + D + 2 * H, resolved_at=S + D + 2 * H,
                        status="resolved")  # fmt: skip
        _rating(conn, b, other, 1, S + 2 * D)
    return World(a, b, agent, cats)


@pytest.fixture
async def queries(database: Database, world: World) -> AsyncIterator[AnalyticsQueries]:
    async with database.sessionmaker() as session:
        yield AnalyticsQueries(session, _context(world.a))


def _context(org: Org) -> TenantContext:
    return TenantContext(org.id, org.admin_id, "admin", uuid7(), 1, frozenset({"analytics.view"}))


async def test_summary_matches_the_hand_computed_values(queries: AnalyticsQueries) -> None:
    summary = await queries.summary(P)
    assert summary.total_tickets == 6  # T1 T2 T3 T4 T5 T8
    assert summary.open_tickets == 2  # T3 escalated, T4 open (a snapshot)
    assert summary.resolved_tickets == 3  # first resolved in P: T1 T2 T6
    assert summary.resolution_rate == Rate(3, 6)  # T1 T2 resolved, T8 closed, before the end
    assert summary.resolution_time == Duration(3, 132000.0, 100800.0)  # T1 T2 T6
    assert summary.first_response_time == Duration(5, 6840.0, 7200.0)  # T1 T2 T3 T5 T8
    assert summary.unanswered_tickets == 1  # T4
    assert summary.escalation_rate == Rate(1, 6)  # T3
    assert summary.reopen_rate == Rate(1, 3)  # T2 of T1 T2 T6
    assert summary.csat == Csat(3, 2, 11 / 3)  # 5, 2, 4
    assert summary.csat.satisfied_rate == pytest.approx(2 / 3)
    assert summary.sla == SLA_NOT_CONFIGURED and not summary.sla.available


async def test_previous_period_for_comparison(queries: AnalyticsQueries) -> None:
    previous = await queries.summary(P.previous())
    assert previous.period == Period(S - 10 * D, S)
    assert previous.total_tickets == 2  # T6 T7
    assert previous.resolved_tickets == 1  # T7
    assert previous.resolution_rate == Rate(1, 2)  # T7 (T6 resolved only after S)
    assert previous.escalation_rate == Rate(1, 2)  # T7
    assert previous.first_response_time == Duration(2, 45000.0, 45000.0)  # T6 86400, T7 3600
    assert previous.csat == Csat(1, 0, 1.0)


async def test_filters_use_current_values(queries: AnalyticsQueries, world: World) -> None:
    medium = await queries.summary(P, Filters(priority="medium"))
    assert (medium.total_tickets, medium.resolved_tickets) == (3, 2)  # T2 T5 T8; T2 T6
    payments = await queries.summary(P, Filters(category_id=world.categories["payment_issues"]))
    assert payments.total_tickets == 2 and payments.csat == Csat(1, 1, 5.0)  # T1 T4; T1
    mine = await queries.summary(P, Filters(assignee_id=world.agent_id))
    assert mine.total_tickets == 4 and mine.unanswered_tickets == 0  # T1 T3 T5 T8


async def test_empty_period_has_no_rates(queries: AnalyticsQueries) -> None:
    summary = await queries.summary(Period(S - 400 * D, S - 399 * D))
    assert summary.total_tickets == 0
    assert summary.resolution_rate.value is None and summary.reopen_rate.value is None
    assert summary.first_response_time == Duration(0, None, None)
    assert summary.csat == Csat(0, 0, None) and summary.csat.satisfied_rate is None
    assert summary.open_tickets == 2  # the snapshot does not depend on the period


async def test_daily_trend_fills_empty_days(queries: AnalyticsQueries) -> None:
    points = await queries.trend(P, metric="created", granularity="day", timezone="UTC")
    assert [(p.bucket.day, p.count) for p in points] == [
        (1, 1), (2, 0), (3, 1), (4, 1), (5, 1), (6, 1), (7, 0), (8, 0), (9, 0), (10, 1),
    ]  # fmt: skip


async def test_trend_buckets_follow_the_organisation_timezone(queries: AnalyticsQueries) -> None:
    # T5 (10 Mar 23:00 UTC) is 11 Mar 04:30 in Kolkata; T6 (27 Feb UTC) falls outside.
    period = period_for_dates(date(2026, 3, 1), date(2026, 3, 11), "Asia/Kolkata")
    points = await queries.trend(
        period, metric="created", granularity="day", timezone="Asia/Kolkata"
    )
    counts = {p.bucket: p.count for p in points}
    assert len(points) == 11 and sum(counts.values()) == 6
    assert counts[date(2026, 3, 10)] == 0 and counts[date(2026, 3, 11)] == 1


async def test_monthly_trends(queries: AnalyticsQueries) -> None:
    period = Period(datetime(2026, 2, 1, tzinfo=UTC), datetime(2026, 4, 1, tzinfo=UTC))
    created = await queries.trend(period, metric="created", granularity="month", timezone="UTC")
    assert [(p.bucket, p.count) for p in created] == [(date(2026, 2, 1), 2), (date(2026, 3, 1), 6)]
    resolved = await queries.trend(period, metric="resolved", granularity="month", timezone="UTC")
    assert [p.count for p in resolved] == [1, 4]  # T7; T1 T2 T5 T6


async def test_distributions(queries: AnalyticsQueries) -> None:
    category = await queries.distribution(P, dimension="category")
    assert [(r.key, r.count) for r in category] == [
        ("delivery_issues", 2), ("payment_issues", 2), ("product_complaints", 1),
        ("uncategorised", 1),
    ]  # fmt: skip
    assert category[-1].label == "Uncategorised"
    priority = await queries.distribution(P, dimension="priority")
    assert [(r.key, r.count) for r in priority] == [
        ("medium", 3),
        ("critical", 1),
        ("high", 1),
        ("low", 1),
    ]
    status = await queries.distribution(P, dimension="status")
    assert {r.key: r.count for r in status} == {
        "closed": 2,
        "resolved": 2,
        "escalated": 1,
        "open": 1,
    }
    sentiment = await queries.distribution(P, dimension="sentiment")
    assert [(r.key, r.count) for r in sentiment] == [("not_analysed", 6)]


async def test_agent_table(queries: AnalyticsQueries, world: World) -> None:
    rows = await queries.agents(P)
    assert [r.full_name for r in rows] == ["Ada Admin", "Gil Agent"]  # staff only
    admin, agent = rows
    assert (admin.assigned, admin.resolved) == (1, 1)  # T2
    assert admin.first_response_time == Duration(1, 14400.0, 14400.0)
    assert admin.resolution_time == Duration(1, 100800.0, 100800.0)
    assert admin.csat == Csat(1, 0, 2.0)
    assert (agent.assigned, agent.resolved) == (4, 2)  # T1 T3 T5 T8; T1 T6
    assert agent.first_response_time == Duration(4, 4950.0, 5400.0)
    assert agent.resolution_time == Duration(2, 147600.0, 147600.0)
    assert agent.csat == Csat(2, 2, 4.5)
    assert agent.active and not agent.sla.available
    only = await queries.agents(P, Filters(assignee_id=world.agent_id))
    assert [r.user_id for r in only] == [world.agent_id]


async def test_other_organisations_are_invisible(database: Database, world: World) -> None:
    async with database.sessionmaker() as session:
        summary = await AnalyticsQueries(session, _context(world.b)).summary(P)
    assert (summary.total_tickets, summary.resolved_tickets) == (1, 1)
    assert summary.csat == Csat(1, 0, 1.0)


async def test_a_session_bound_elsewhere_is_refused(database: Database, world: World) -> None:
    async with database.sessionmaker() as session:
        bind_tenant(session, world.b.id)
        with pytest.raises(RuntimeError):
            AnalyticsQueries(session, _context(world.a))
