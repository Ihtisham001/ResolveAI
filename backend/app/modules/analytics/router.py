"""Analytics API (P8-T2; FR-7.1 to FR-7.5; API_DESIGN.md "Analytics").

Admins only (``analytics.view``). Every route takes the same period and filters:

* ``from`` / ``to``: local days in the organisation's timezone, inclusive. Default: the 30 days
  ending today. At most 366 days per request (D-P8T2-2) so one request stays cheap.
* ``category_id``, ``priority``, ``agent_id``: one value each (D-P8T2-1; FR-7.4's lists are an
  enhancement). Ids of another organisation simply match nothing.

Figures follow ``metrics`` (PRODUCT_REQUIREMENTS.md §6). ``/analytics/export`` returns one report
as CSV and writes an audit event (FR-7.5); cells that a spreadsheet would run as a formula are
prefixed with an apostrophe (D-P8T2-3).
"""

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import select

from app.core.errors import AppError
from app.modules.analytics import metrics as m
from app.modules.analytics.schemas import (
    AgentRowOut,
    AgentsOut,
    CsatOut,
    DistributionOut,
    DistributionRowOut,
    DurationOut,
    PeriodOut,
    SlaOut,
    SlaReportOut,
    SummaryMetrics,
    SummaryOut,
    TrendOut,
    TrendPointOut,
)
from app.modules.audit.recorder import record_audit
from app.modules.auth.dependencies import Auth, ClientIp, CurrentContext, TenantDb, require
from app.modules.organizations.models import Organization
from app.modules.tickets.schemas import Priority

router = APIRouter(tags=["analytics"], dependencies=[require("analytics.view")])

DEFAULT_DAYS = 30
MAX_DAYS = 366
Report = Literal["summary", "agents", "trends", "distribution"]
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


class QueryError(AppError):
    status_code = 422
    error_type = "validation-error"
    title = "Validation error"

    def __init__(self, field: str, message: str) -> None:
        errors = [{"loc": ["query", field], "msg": message, "type": "value_error"}]
        super().__init__("The request contains invalid data.", errors=errors)


@dataclass(frozen=True)
class Scope:
    queries: m.AnalyticsQueries
    timezone: str
    first_day: date
    last_day: date
    period: m.Period
    filters: m.Filters

    def out(self, period: m.Period | None = None) -> PeriodOut:
        period = period or self.period
        zone = ZoneInfo(self.timezone)
        return PeriodOut(
            first_day=period.start.astimezone(zone).date(),
            last_day=(period.end - timedelta(microseconds=1)).astimezone(zone).date(),
            start=period.start,
            end=period.end,
        )


async def get_scope(
    db: TenantDb,
    context: CurrentContext,
    auth: Auth,
    first: Annotated[date | None, Query(alias="from", description="First local day")] = None,
    last: Annotated[
        date | None, Query(alias="to", description="Last local day (inclusive)")
    ] = None,
    category_id: uuid.UUID | None = None,
    priority: Priority | None = None,
    agent_id: uuid.UUID | None = None,
) -> Scope:
    # Binds the session to the caller's organisation.
    queries = m.AnalyticsQueries(db, context, now=auth.now())
    timezone = (
        await db.execute(
            select(Organization.timezone).where(Organization.id == context.organization_id)
        )
    ).scalar_one()
    today = auth.now().astimezone(ZoneInfo(timezone)).date()
    last = last or today
    first = first or last - timedelta(days=DEFAULT_DAYS - 1)
    if first > last:
        raise QueryError("from", "must not be after 'to'")
    if (last - first).days + 1 > MAX_DAYS:
        raise QueryError("to", f"a period covers at most {MAX_DAYS} days")
    return Scope(
        queries,
        timezone,
        first,
        last,
        m.period_for_dates(first, last, timezone),
        m.Filters(category_id=category_id, priority=priority, assignee_id=agent_id),
    )


ScopeDep = Annotated[Scope, Depends(get_scope)]


async def _summary(scope: Scope) -> SummaryOut:
    current = await scope.queries.summary(scope.period, scope.filters)
    previous_period = scope.period.previous()
    previous = await scope.queries.summary(previous_period, scope.filters)
    return SummaryOut(
        timezone=scope.timezone,
        period=scope.out(),
        previous_period=scope.out(previous_period),
        current=SummaryMetrics.of(current),
        previous=SummaryMetrics.of(previous),
        sla=SlaOut.of(current.sla),
        previous_sla=SlaOut.of(previous.sla),
    )


async def _trend(scope: Scope, metric: m.TrendMetric, granularity: m.Granularity) -> TrendOut:
    points = await scope.queries.trend(
        scope.period,
        metric=metric,
        granularity=granularity,
        timezone=scope.timezone,
        filters=scope.filters,
    )
    return TrendOut(
        timezone=scope.timezone,
        period=scope.out(),
        metric=metric,
        granularity=granularity,
        points=[TrendPointOut(bucket=p.bucket, count=p.count) for p in points],
    )


async def _distribution(scope: Scope, dimension: m.Dimension) -> DistributionOut:
    rows = await scope.queries.distribution(
        scope.period, dimension=dimension, filters=scope.filters
    )
    return DistributionOut(
        timezone=scope.timezone,
        period=scope.out(),
        dimension=dimension,
        rows=[DistributionRowOut(key=r.key, label=r.label, count=r.count) for r in rows],
    )


async def _agents(scope: Scope) -> AgentsOut:
    rows = await scope.queries.agents(scope.period, scope.filters)
    return AgentsOut(
        timezone=scope.timezone,
        period=scope.out(),
        rows=[
            AgentRowOut(
                user_id=r.user_id,
                full_name=r.full_name,
                active=r.active,
                assigned=r.assigned,
                resolved=r.resolved,
                first_response_time=DurationOut.of(r.first_response_time),
                resolution_time=DurationOut.of(r.resolution_time),
                csat=CsatOut.of(r.csat),
                sla=SlaOut.of(r.sla),
            )
            for r in rows
        ],
    )


@router.get("/analytics/summary", response_model=SummaryOut, summary="KPIs and previous period")
async def summary(scope: ScopeDep) -> SummaryOut:
    return await _summary(scope)


@router.get("/analytics/trends", response_model=TrendOut, summary="Tickets per day or month")
async def trends(
    scope: ScopeDep, metric: m.TrendMetric = "created", granularity: m.Granularity = "day"
) -> TrendOut:
    return await _trend(scope, metric, granularity)


@router.get(
    "/analytics/distribution",
    response_model=DistributionOut,
    summary="Tickets created in the period by category, priority, status or sentiment",
)
async def distribution(scope: ScopeDep, dimension: m.Dimension = "category") -> DistributionOut:
    return await _distribution(scope, dimension)


@router.get("/analytics/agents", response_model=AgentsOut, summary="Agent performance table")
async def agents(scope: ScopeDep) -> AgentsOut:
    return await _agents(scope)


@router.get(
    "/analytics/sla",
    response_model=SlaReportOut,
    summary="SLA compliance: first response and resolution (D-P9T2-2)",
)
async def sla(scope: ScopeDep) -> SlaReportOut:
    status = await scope.queries.sla(scope.period, scope.filters)
    return SlaReportOut(timezone=scope.timezone, period=scope.out(), sla=SlaOut.of(status))


def _compliance(sla: SlaOut, target: str) -> float | str | None:
    if not sla.available:
        return "not configured"
    rate = sla.first_response if target == "first_response" else sla.resolution
    return rate.value if rate else None


def _cell(value: Any) -> Any:
    """CSV/formula injection guard: text a spreadsheet would evaluate starts with ``'``."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return "" if value is None else value


def _rows_summary(data: SummaryOut) -> list[list[Any]]:
    def flat(metrics: SummaryMetrics) -> dict[str, Any]:
        return {
            "total_tickets": metrics.total_tickets,
            "open_tickets": metrics.open_tickets,
            "resolved_tickets": metrics.resolved_tickets,
            "resolution_rate": metrics.resolution_rate.value,
            "resolution_time_mean_seconds": metrics.resolution_time.mean_seconds,
            "resolution_time_median_seconds": metrics.resolution_time.median_seconds,
            "first_response_time_mean_seconds": metrics.first_response_time.mean_seconds,
            "first_response_time_median_seconds": metrics.first_response_time.median_seconds,
            "unanswered_tickets": metrics.unanswered_tickets,
            "escalation_rate": metrics.escalation_rate.value,
            "reopen_rate": metrics.reopen_rate.value,
            "csat_responses": metrics.csat.responses,
            "csat_satisfied_rate": metrics.csat.satisfied_rate,
            "csat_mean_rating": metrics.csat.mean_rating,
        }

    current, previous = flat(data.current), flat(data.previous)
    rows: list[list[Any]] = [["metric", "current", "previous"]]
    rows += [[key, current[key], previous[key]] for key in current]
    previous_sla = data.previous_sla
    for target in ("first_response", "resolution"):
        rows.append([
            f"sla_{target}_compliance",
            _compliance(data.sla, target),
            _compliance(previous_sla, target),
        ])  # fmt: skip
    return rows


def _rows_agents(data: AgentsOut) -> list[list[Any]]:
    rows: list[list[Any]] = [[
        "user_id", "full_name", "active", "assigned", "resolved",
        "first_response_mean_seconds", "first_response_median_seconds",
        "resolution_mean_seconds", "resolution_median_seconds",
        "csat_responses", "csat_satisfied_rate", "csat_mean_rating",
        "sla_first_response_compliance", "sla_resolution_compliance",
    ]]  # fmt: skip
    for r in data.rows:
        rows.append([
            str(r.user_id), r.full_name, r.active, r.assigned, r.resolved,
            r.first_response_time.mean_seconds, r.first_response_time.median_seconds,
            r.resolution_time.mean_seconds, r.resolution_time.median_seconds,
            r.csat.responses, r.csat.satisfied_rate, r.csat.mean_rating,
            _compliance(r.sla, "first_response"), _compliance(r.sla, "resolution"),
        ])  # fmt: skip
    return rows


@router.get(
    "/analytics/export",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}},
    summary="One report as CSV (audit-logged)",
)
async def export(
    scope: ScopeDep,
    db: TenantDb,
    context: CurrentContext,
    auth: Auth,
    ip: ClientIp,
    report: Report = "summary",
    file_format: Annotated[Literal["csv"], Query(alias="format")] = "csv",
    metric: m.TrendMetric = "created",
    granularity: m.Granularity = "day",
    dimension: m.Dimension = "category",
) -> Response:
    if report == "summary":
        rows = _rows_summary(await _summary(scope))
    elif report == "agents":
        rows = _rows_agents(await _agents(scope))
    elif report == "trends":
        trend = await _trend(scope, metric, granularity)
        rows = [["bucket", "count"]] + [[p.bucket.isoformat(), p.count] for p in trend.points]
    else:
        dist = await _distribution(scope, dimension)
        rows = [["key", "label", "count"]] + [[r.key, r.label, r.count] for r in dist.rows]
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerows([[_cell(value) for value in row] for row in rows])
    record_audit(
        db,
        organization_id=context.organization_id,
        actor_user_id=context.user_id,
        action="analytics.exported",
        entity_type="organization",
        entity_id=context.organization_id,
        client_ip=ip,
        now=auth.now(),
        report=report,
        first_day=scope.first_day.isoformat(),
        last_day=scope.last_day.isoformat(),
    )
    filename = f"analytics-{report}-{scope.first_day}-{scope.last_day}.csv"
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
