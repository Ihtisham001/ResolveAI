"""Nightly daily metrics and insight detection (P10-T1, P10-T2; FR-9.1, FR-9.2, FR-9.4).

For each organisation, in one transaction bound to it (RLS):

1. **Rebuild** ``daily_ticket_metrics`` for the local days ending yesterday (in the
   organisation's timezone) that the detections below read: delete the range, insert fresh
   rows. Rebuilding a window rather than appending one day makes the job idempotent and picks
   up late changes (a ticket resolved, analysed or re-categorised after its day). Per day and
   scope (``all`` and each category, by the ticket's current category, as in analytics
   D-P8T1-1):
   * ``tickets_created``, ``analysed`` and ``negative`` (latest sentiment) by creation day;
   * ``tickets_resolved`` and ``median_resolution_seconds`` (creation to first resolution) by
     first-resolution day;
   * ``escalations`` by escalation-event day.
2. **Detect** (``detectors.detect``) for each of the last ``CATCH_UP_DAYS`` days, oldest first, so
   a missed night is caught up. A finding is stored in ``business_insights`` with its evidence
   and a template narrative. Re-running the same day updates the same row (the unique finding
   key) and keeps its status. A finding whose window overlaps an insight already stored for the
   same type, metric and scope is the same episode and is not stored again (D-P10T2-3).

The cron job lists organisations through the SECURITY DEFINER ``insight_organizations()``
(identifiers only) and processes each in its own session; one failure does not stop the others.
"""

import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ids import uuid7
from app.core.logging import get_logger
from app.core.tenancy import bind_tenant
from app.modules.analytics.metrics import period_for_dates
from app.modules.insights.detectors import (
    BASELINE_DAYS,
    CURRENT_DAYS,
    DETECTOR_VERSION,
    DayValues,
    Finding,
    detect,
)
from app.modules.insights.models import ALL_SCOPE, BusinessInsight, DailyTicketMetric
from app.modules.insights.narratives import narrative
from app.modules.organizations.models import Organization
from app.modules.tickets.models import TicketCategory

logger = get_logger(__name__)

REBUILD_DAYS: Final = CURRENT_DAYS + BASELINE_DAYS  # everything one window's detection reads
CATCH_UP_DAYS: Final = 3

# Each query groups by local day and by (local day, category): GROUPING() tells the "all" rows
# from the per-category ones (uncategorised tickets count only in "all").
_CREATED = """
    SELECT d, category_id, GROUPING(category_id) AS whole, count(*) AS tickets_created,
           count(label) AS analysed, count(*) FILTER (WHERE label = 'negative') AS negative
    FROM (SELECT (t.created_at AT TIME ZONE :tz)::date AS d, t.category_id,
                 s.sentiment_label AS label
          FROM tickets t
          LEFT JOIN LATERAL (SELECT a.sentiment_label FROM ticket_ai_analyses a
                             WHERE a.organization_id = :org AND a.ticket_id = t.id
                               AND a.sentiment_label IS NOT NULL
                             ORDER BY a.created_at DESC LIMIT 1) s ON true
          WHERE t.organization_id = :org AND t.created_at >= :start AND t.created_at < :end) x
    GROUP BY GROUPING SETS ((d), (d, category_id))
"""
_RESOLVED = """
    SELECT d, category_id, GROUPING(category_id) AS whole, count(*) AS tickets_resolved,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY seconds) AS median_resolution_seconds
    FROM (SELECT (t.first_resolved_at AT TIME ZONE :tz)::date AS d, t.category_id,
                 extract(epoch FROM t.first_resolved_at - t.created_at) AS seconds
          FROM tickets t
          WHERE t.organization_id = :org AND t.first_resolved_at >= :start
            AND t.first_resolved_at < :end) x
    GROUP BY GROUPING SETS ((d), (d, category_id))
"""
_ESCALATED = """
    SELECT d, category_id, GROUPING(category_id) AS whole, count(*) AS escalations
    FROM (SELECT (e.created_at AT TIME ZONE :tz)::date AS d, t.category_id
          FROM ticket_events e
          JOIN tickets t ON t.organization_id = e.organization_id AND t.id = e.ticket_id
          WHERE e.organization_id = :org AND e.event_type = 'escalated'
            AND e.created_at >= :start AND e.created_at < :end) x
    GROUP BY GROUPING SETS ((d), (d, category_id))
"""


@dataclass(frozen=True)
class RunSummary:
    organization_id: uuid.UUID
    last_day: date
    metric_rows: int
    insights_stored: int


def _scope(row: Any) -> str | None:
    if row.whole:
        return ALL_SCOPE
    return str(row.category_id) if row.category_id is not None else None


async def rebuild_metrics(
    session: AsyncSession, organization_id: uuid.UUID, first: date, last: date, tz: str
) -> int:
    """Replace the metrics of local days ``first`` to ``last``. Returns the rows written."""
    period = period_for_dates(first, last, tz)
    params = {"org": organization_id, "tz": tz, "start": period.start, "end": period.end}
    values: dict[tuple[date, str], dict[str, Any]] = defaultdict(dict)
    for sql in (_CREATED, _RESOLVED, _ESCALATED):
        for row in (await session.execute(text(sql), params)).all():
            scope = _scope(row)
            if scope is None:
                continue
            fields = dict(row._mapping)
            for key in ("d", "category_id", "whole"):
                fields.pop(key)
            values[(row.d, scope)].update(fields)
    await session.execute(
        delete(DailyTicketMetric).where(
            DailyTicketMetric.organization_id == organization_id,
            DailyTicketMetric.metric_date.between(first, last),
        )
    )
    session.add_all(
        DailyTicketMetric(
            organization_id=organization_id,
            metric_date=day,
            scope_key=scope,
            category_id=None if scope == ALL_SCOPE else uuid.UUID(scope),
            **{
                key: (float(v) if key == "median_resolution_seconds" else int(v))
                for key, v in fields.items()
            },
        )
        for (day, scope), fields in sorted(values.items())
    )
    await session.flush()
    return len(values)


async def _series(
    session: AsyncSession, organization_id: uuid.UUID, first: date, last: date
) -> dict[str, dict[date, DayValues]]:
    rows = await session.scalars(
        select(DailyTicketMetric).where(
            DailyTicketMetric.organization_id == organization_id,
            DailyTicketMetric.metric_date.between(first, last),
        )
    )
    out: dict[str, dict[date, DayValues]] = defaultdict(dict)
    for r in rows:
        out[r.scope_key][r.metric_date] = DayValues(
            created=r.tickets_created,
            resolved=r.tickets_resolved,
            median_resolution_seconds=r.median_resolution_seconds,
            analysed=r.analysed,
            negative=r.negative,
        )
    return out


async def _history_start(session: AsyncSession, organization_id: uuid.UUID, tz: str) -> date | None:
    first = await session.scalar(
        text("SELECT min(created_at) FROM tickets WHERE organization_id = :org"),
        {"org": organization_id},
    )
    return first.astimezone(ZoneInfo(tz)).date() if first else None


def _ticket_link(finding: Finding, scope: str) -> dict[str, Any]:
    """Inbox filters that show the tickets behind a finding (evidence link, FR-9.4)."""
    link: dict[str, Any] = {
        "created_from": finding.windows.current_start.isoformat(),
        "created_to": finding.windows.current_end.isoformat(),
    }
    if scope != ALL_SCOPE:
        link["category"] = scope
    return link


async def _store(
    session: AsyncSession,
    organization_id: uuid.UUID,
    finding: Finding,
    scope: str,
    scope_name: str | None,
) -> bool:
    w = finding.windows
    same_episode = await session.scalar(
        select(BusinessInsight.id)
        .where(
            BusinessInsight.organization_id == organization_id,
            BusinessInsight.insight_type == finding.insight_type,
            BusinessInsight.metric == finding.metric,
            BusinessInsight.scope_key == scope,
            BusinessInsight.current_end >= w.current_start,
            BusinessInsight.current_start <= w.current_end,
            ~(
                (BusinessInsight.current_start == w.current_start)
                & (BusinessInsight.current_end == w.current_end)
            ),
        )
        .limit(1)
    )
    if same_episode is not None:
        return False
    measured = {
        "current_value": finding.current_value,
        "baseline_value": finding.baseline_value,
        "change_pct": finding.change_pct,
        "score": finding.score,
        "evidence": finding.evidence | {"tickets": _ticket_link(finding, scope)},
        "narrative": narrative(finding, scope_name),
        "detector_version": DETECTOR_VERSION,
    }
    await session.execute(
        insert(BusinessInsight)
        .values(
            id=uuid7(),
            organization_id=organization_id,
            insight_type=finding.insight_type,
            metric=finding.metric,
            scope_key=scope,
            category_id=None if scope == ALL_SCOPE else uuid.UUID(scope),
            current_start=w.current_start,
            current_end=w.current_end,
            baseline_start=w.baseline_start,
            baseline_end=w.baseline_end,
            **measured,
        )
        .on_conflict_do_update(constraint="uq_business_insights_finding", set_=measured)
    )
    return True


async def run_in_session(
    session: AsyncSession, organization_id: uuid.UUID, now: datetime
) -> RunSummary:
    """Rebuild and detect inside ``session``, which must be bound to the organisation."""
    tz = (
        await session.scalar(
            select(Organization.timezone).where(Organization.id == organization_id)
        )
    ) or "UTC"
    last = now.astimezone(ZoneInfo(tz)).date() - timedelta(days=1)
    # Every day any of the catch-up windows reads.
    first = last - timedelta(days=REBUILD_DAYS + CATCH_UP_DAYS - 2)
    rows = await rebuild_metrics(session, organization_id, first, last, tz)
    series = await _series(session, organization_id, first, last)
    history = await _history_start(session, organization_id, tz)
    names = dict(
        (
            await session.execute(
                select(TicketCategory.id, TicketCategory.name).where(
                    TicketCategory.organization_id == organization_id
                )
            )
        ).all()
    )
    stored = 0
    for back in range(CATCH_UP_DAYS - 1, -1, -1):
        day = last - timedelta(days=back)
        for scope, data in sorted(series.items()):
            name = None if scope == ALL_SCOPE else names.get(uuid.UUID(scope))
            for finding in detect(data, day, history_start=history):
                stored += await _store(session, organization_id, finding, scope, name)
    return RunSummary(organization_id, last, rows, stored)


async def run_for_organization(
    sessionmaker: async_sessionmaker[AsyncSession],
    organization_id: uuid.UUID,
    *,
    clock: Callable[[], datetime],
) -> RunSummary:
    async with sessionmaker() as session:
        bind_tenant(session, organization_id)
        async with session.begin():
            return await run_in_session(session, organization_id, clock())


def _now() -> datetime:
    return datetime.now(UTC)


async def run_insights(ctx: dict[str, Any]) -> int:
    """Nightly cron: rebuild metrics and detect for every organisation. Returns insights stored."""
    # The SECURITY DEFINER lookup returns only identifiers; each organisation is then processed
    # in its own bound session. No organisation is bound here.
    async with ctx["db"].sessionmaker() as session, session.begin():
        organizations = list(
            await session.scalars(text("SELECT organization_id FROM insight_organizations()"))
        )
    stored = 0
    for organization_id in organizations:
        try:
            summary = await run_for_organization(
                ctx["db"].sessionmaker, organization_id, clock=_now
            )
        except Exception:  # one organisation's failure must not stop the others
            logger.exception("insights_failed", organization_id=str(organization_id))
            continue
        stored += summary.insights_stored
    logger.info("insights_run", organizations=len(organizations), stored=stored)
    return stored
