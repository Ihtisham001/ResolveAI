"""Support analytics metric queries (P8-T1; PRODUCT_REQUIREMENTS.md §6, FR-7.1 to FR-7.4).

Every metric follows its written definition in PRODUCT_REQUIREMENTS.md §6 over a period
``[start, end)``. Decisions where the definition leaves room (D-P8T1-1 to D-P8T1-6, also listed
under PRODUCT_REQUIREMENTS.md §6):

* D-P8T1-1 **Filters use a ticket's current values**: category, priority and assignee as they
  are now, not as they were in the period (no history replay).
* D-P8T1-2 **Resolution time** is measured on the tickets resolved (first time) in the period;
  **first response time** on the tickets created in the period, with responses counted whenever
  they happened up to now. Tickets without a public staff reply are counted, not averaged.
* D-P8T1-3 **Resolution rate**: tickets created in the period that were first resolved, or
  closed, before ``end``.
* D-P8T1-4 **Reopen rate**: tickets resolved (first time) in the period that have been reopened
  since (``reopen_count > 0``).
* D-P8T1-5 **SLA compliance is unavailable** while the organisation has no SLA policy; the
  layer says so explicitly (``SLA_NOT_CONFIGURED``) instead of reporting 0 % or 100 %.
* D-P9T2-2 **SLA compliance** (Phase 9), first response and resolution separately: of the
  tickets whose due time falls in the period and whose outcome is known by now (met, or due time
  passed), the share met on time. Targets still running are left out, and so is a first
  response that stopped applying because the ticket was closed before it was due
  (app/modules/sla/rules.py). Resolution is met by the first resolution or by closing.
* D-P8T1-6 **Agent table**: staff are the users whose role reads every ticket
  (``tickets.read.all``); a ticket counts for its current assignee.

Rates are fractions (0 to 1) with their numerator and denominator; a rate over nothing is
``None``, never 0. Durations are seconds. Everything runs in a session bound to the caller's
organisation (RLS) and every query also filters on ``organization_id`` explicitly. The SQL is
built only from the fixed fragments in this module; every value is a bound parameter.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import TenantContext, bind_tenant, bound_tenant
from app.modules.tickets import state_machine as sm

OPEN_STATUSES: Final = (sm.OPEN, sm.IN_PROGRESS, sm.PENDING, sm.ESCALATED)
Granularity = Literal["day", "month"]
TrendMetric = Literal["created", "resolved"]
Dimension = Literal["category", "priority", "status", "sentiment"]
UNCATEGORISED: Final = "uncategorised"
NOT_ANALYSED: Final = "not_analysed"


# ----------------------------------------------------------------------------- periods


@dataclass(frozen=True)
class Period:
    """A half-open time range ``[start, end)`` in UTC."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("period bounds must be timezone-aware")
        if self.start >= self.end:
            raise ValueError("a period must end after it starts")

    @property
    def length(self) -> timedelta:
        return self.end - self.start

    def previous(self) -> "Period":
        """The period of equal length that ends where this one starts (§6 comparisons)."""
        return Period(self.start - self.length, self.start)


def period_for_dates(first: date, last: date, timezone: str) -> Period:
    """Whole local days ``first`` to ``last`` (inclusive) in the organisation's timezone."""
    if last < first:
        raise ValueError("the last day is before the first")
    zone = ZoneInfo(timezone)
    start = datetime.combine(first, time(), zone).astimezone(UTC)
    end = datetime.combine(last + timedelta(days=1), time(), zone).astimezone(UTC)
    return Period(start, end)


# ----------------------------------------------------------------------------- results


@dataclass(frozen=True)
class Filters:
    category_id: uuid.UUID | None = None
    priority: str | None = None
    assignee_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Rate:
    numerator: int
    denominator: int

    @property
    def value(self) -> float | None:
        return self.numerator / self.denominator if self.denominator else None


@dataclass(frozen=True)
class Duration:
    count: int
    mean_seconds: float | None
    median_seconds: float | None


@dataclass(frozen=True)
class Csat:
    responses: int
    satisfied: int  # ratings of 4 or 5
    mean_rating: float | None

    @property
    def satisfied_rate(self) -> float | None:
        return self.satisfied / self.responses if self.responses else None


@dataclass(frozen=True)
class SlaStatus:
    available: bool
    reason: str | None = None
    first_response: Rate | None = None  # D-P9T2-2; None when unavailable
    resolution: Rate | None = None


SLA_NOT_CONFIGURED: Final = SlaStatus(
    available=False, reason="No SLA policy has been set up for this organisation."
)


@dataclass(frozen=True)
class Summary:
    period: Period
    total_tickets: int
    open_tickets: int  # snapshot now, not bound to the period
    resolved_tickets: int
    resolution_rate: Rate
    resolution_time: Duration
    first_response_time: Duration
    unanswered_tickets: int
    escalation_rate: Rate
    reopen_rate: Rate
    csat: Csat
    sla: SlaStatus = SLA_NOT_CONFIGURED


@dataclass(frozen=True)
class TrendPoint:
    bucket: date  # first local day of the bucket
    count: int


@dataclass(frozen=True)
class DistributionRow:
    key: str
    label: str
    count: int


@dataclass(frozen=True)
class AgentRow:
    user_id: uuid.UUID
    full_name: str
    active: bool
    assigned: int
    resolved: int
    first_response_time: Duration
    resolution_time: Duration
    csat: Csat
    sla: SlaStatus = field(default=SLA_NOT_CONFIGURED)


# ----------------------------------------------------------------------------- queries

_CREATED = "t.created_at >= :start AND t.created_at < :end"
_RESOLVED = "t.first_resolved_at >= :start AND t.first_resolved_at < :end"
_RES_SECONDS = "extract(epoch FROM t.first_resolved_at - t.created_at)"
_FRT_SECONDS = "extract(epoch FROM t.first_response_at - t.created_at)"
_ANSWERED = f"{_CREATED} AND t.first_response_at IS NOT NULL"
# D-P9T2-2: SLA targets due in the period whose outcome is known by :now, and those met.
_FR_DUE = (
    "t.first_response_due_at >= :start AND t.first_response_due_at < :end "
    "AND (t.first_response_at IS NOT NULL OR (t.first_response_due_at <= :now "
    "AND NOT (t.status = 'closed' AND t.closed_at < t.first_response_due_at)))"
)
_FR_MET = f"{_FR_DUE} AND t.first_response_at <= t.first_response_due_at"
_RES_DONE = "COALESCE(t.first_resolved_at, CASE WHEN t.status = 'closed' THEN t.closed_at END)"
_RES_DUE = (
    "t.resolution_due_at >= :start AND t.resolution_due_at < :end "
    f"AND ({_RES_DONE} IS NOT NULL OR t.resolution_due_at <= :now)"
)
_RES_MET = f"{_RES_DUE} AND {_RES_DONE} <= t.resolution_due_at"
_SLA_COUNTS = (
    f"count(t.id) FILTER (WHERE {_FR_DUE}) AS fr_due, "
    f"count(t.id) FILTER (WHERE {_FR_MET}) AS fr_met, "
    f"count(t.id) FILTER (WHERE {_RES_DUE}) AS res_due, "
    f"count(t.id) FILTER (WHERE {_RES_MET}) AS res_met"
)
_OPEN = "t.status IN ('open', 'in_progress', 'pending', 'escalated')"


def _durations(name: str, seconds: str, where: str) -> str:
    return (
        f"count(*) FILTER (WHERE {where}) AS {name}_n, "
        f"avg({seconds}) FILTER (WHERE {where}) AS {name}_mean, "
        f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {seconds}) FILTER (WHERE {where}) "
        f"AS {name}_median"
    )


def _duration(row: RowMapping, name: str) -> Duration:
    mean, median = row[f"{name}_mean"], row[f"{name}_median"]
    return Duration(
        count=int(row[f"{name}_n"]),
        mean_seconds=None if mean is None else float(mean),
        median_seconds=None if median is None else float(median),
    )


def _csat(responses: int, satisfied: int, mean: Any) -> Csat:
    return Csat(responses, satisfied, None if mean is None else float(mean))


class AnalyticsQueries:
    """Metric queries for one organisation (the caller's)."""

    def __init__(
        self, session: AsyncSession, context: TenantContext, *, now: datetime | None = None
    ) -> None:
        bound = bound_tenant(session)
        if bound is None:
            bind_tenant(session, context.organization_id)
        elif bound != context.organization_id:
            raise RuntimeError("the session is bound to a different organisation")
        self._session = session
        self._org = context.organization_id
        self._now = now or datetime.now(UTC)  # when "due time passed" is judged (D-P9T2-2)
        self._configured: bool | None = None

    def _filters(self, filters: Filters, params: dict[str, Any], *, assignee: bool = True) -> str:
        """Fixed SQL fragments for the filters that are set; the values are bound."""
        sql = ""
        if filters.category_id is not None:
            sql += " AND t.category_id = :category_id"
            params["category_id"] = filters.category_id
        if filters.priority is not None:
            sql += " AND t.priority = :priority"
            params["priority"] = filters.priority
        if assignee and filters.assignee_id is not None:
            sql += " AND t.assignee_id = :assignee_id"
            params["assignee_id"] = filters.assignee_id
        return sql

    def _params(self, period: Period) -> dict[str, Any]:
        return {"org": self._org, "start": period.start, "end": period.end, "now": self._now}

    async def _sla_status(self, row: RowMapping) -> SlaStatus:
        """Compliance from a row with ``_SLA_COUNTS``; unavailable without any policy."""
        if self._configured is None:
            self._configured = bool(
                await self._session.scalar(
                    text("SELECT EXISTS (SELECT 1 FROM sla_policies WHERE organization_id = :org)"),
                    {"org": self._org},
                )
            )
        if not self._configured:
            return SLA_NOT_CONFIGURED
        return SlaStatus(
            available=True,
            first_response=Rate(int(row["fr_met"]), int(row["fr_due"])),
            resolution=Rate(int(row["res_met"]), int(row["res_due"])),
        )

    async def sla(self, period: Period, filters: Filters = Filters()) -> SlaStatus:
        params = self._params(period)
        where = self._filters(filters, params)
        (row,) = await self._rows(
            f"SELECT {_SLA_COUNTS} FROM tickets t WHERE t.organization_id = :org{where}", params
        )
        return await self._sla_status(row)

    async def _rows(self, sql: str, params: dict[str, Any]) -> Sequence[RowMapping]:
        return (await self._session.execute(text(sql), params)).mappings().all()

    async def summary(self, period: Period, filters: Filters = Filters()) -> Summary:
        params = self._params(period)
        where = self._filters(filters, params)
        escalated = (
            "EXISTS (SELECT 1 FROM ticket_events e WHERE e.organization_id = :org "
            "AND e.ticket_id = t.id AND e.event_type = 'escalated')"
        )
        (row,) = await self._rows(
            f"""
            SELECT
              count(*) FILTER (WHERE {_CREATED}) AS total,
              count(*) FILTER (WHERE {_OPEN}) AS open_now,
              count(*) FILTER (WHERE {_RESOLVED}) AS resolved,
              count(*) FILTER (WHERE {_CREATED} AND (t.first_resolved_at < :end
                                                     OR t.closed_at < :end)) AS resolved_by_end,
              count(*) FILTER (WHERE {_RESOLVED} AND t.reopen_count > 0) AS reopened,
              count(*) FILTER (WHERE {_CREATED} AND t.first_response_at IS NULL) AS unanswered,
              count(*) FILTER (WHERE {_CREATED} AND {escalated}) AS escalated,
              {_durations("res", _RES_SECONDS, _RESOLVED)},
              {_durations("frt", _FRT_SECONDS, _ANSWERED)},
              {_SLA_COUNTS}
            FROM tickets t
            WHERE t.organization_id = :org{where}
            """,
            params,
        )
        (feedback,) = await self._rows(
            f"""
            SELECT count(*) AS n, count(*) FILTER (WHERE f.rating >= 4) AS satisfied,
                   avg(f.rating) AS mean
            FROM customer_feedback f
            JOIN tickets t ON t.organization_id = :org AND t.id = f.ticket_id
            WHERE f.organization_id = :org AND f.created_at >= :start AND f.created_at < :end
                  {where}
            """,
            params,
        )
        total, resolved = int(row["total"]), int(row["resolved"])
        return Summary(
            period=period,
            total_tickets=total,
            open_tickets=int(row["open_now"]),
            resolved_tickets=resolved,
            resolution_rate=Rate(int(row["resolved_by_end"]), total),
            resolution_time=_duration(row, "res"),
            first_response_time=_duration(row, "frt"),
            unanswered_tickets=int(row["unanswered"]),
            escalation_rate=Rate(int(row["escalated"]), total),
            reopen_rate=Rate(int(row["reopened"]), resolved),
            csat=_csat(int(feedback["n"]), int(feedback["satisfied"]), feedback["mean"]),
            sla=await self._sla_status(row),
        )

    async def trend(
        self,
        period: Period,
        *,
        metric: TrendMetric,
        granularity: Granularity,
        timezone: str,
        filters: Filters = Filters(),
    ) -> list[TrendPoint]:
        """Counts per local day or month, with empty buckets as 0 (FR-7.2)."""
        if granularity not in ("day", "month"):
            raise ValueError(f"unknown granularity {granularity!r}")
        column = {"created": "t.created_at", "resolved": "t.first_resolved_at"}[metric]
        params = self._params(period) | {"tz": timezone, "unit": granularity}
        where = self._filters(filters, params)
        rows = await self._rows(
            f"""
            SELECT date_trunc(:unit, {column} AT TIME ZONE :tz)::date AS bucket, count(*) AS n
            FROM tickets t
            WHERE t.organization_id = :org AND {column} >= :start AND {column} < :end{where}
            GROUP BY 1
            """,
            params,
        )
        counts = {row["bucket"]: int(row["n"]) for row in rows}
        return [TrendPoint(b, counts.get(b, 0)) for b in _buckets(period, granularity, timezone)]

    async def distribution(
        self, period: Period, *, dimension: Dimension, filters: Filters = Filters()
    ) -> list[DistributionRow]:
        """Tickets created in the period by category, priority, status (now) or sentiment (the
        latest analysis with a sentiment); largest first."""
        params = self._params(period)
        where = self._filters(filters, params)
        if dimension == "category":
            key, label = f"coalesce(c.key, '{UNCATEGORISED}')", "coalesce(c.name, 'Uncategorised')"
            join = (
                "LEFT JOIN ticket_categories c ON c.organization_id = :org AND c.id = t.category_id"
            )
        elif dimension in ("priority", "status"):
            key, label, join = f"t.{dimension}", f"t.{dimension}", ""
        elif dimension == "sentiment":
            key = label = f"coalesce(s.sentiment_label, '{NOT_ANALYSED}')"
            join = (
                "LEFT JOIN LATERAL (SELECT a.sentiment_label FROM ticket_ai_analyses a "
                "WHERE a.organization_id = :org AND a.ticket_id = t.id "
                "AND a.sentiment_label IS NOT NULL ORDER BY a.created_at DESC LIMIT 1) s ON true"
            )
        else:
            raise ValueError(f"unknown dimension {dimension!r}")
        rows = await self._rows(
            f"""
            SELECT {key} AS key, {label} AS label, count(*) AS n
            FROM tickets t {join}
            WHERE t.organization_id = :org AND {_CREATED}{where}
            GROUP BY 1, 2
            ORDER BY n DESC, key
            """,
            params,
        )
        return [DistributionRow(row["key"], row["label"], int(row["n"])) for row in rows]

    async def agents(self, period: Period, filters: Filters = Filters()) -> list[AgentRow]:
        """FR-7.3: one row per staff member (D-P8T1-6); ``filters.assignee_id`` keeps one."""
        params = self._params(period)
        ticket_where = self._filters(filters, params, assignee=False)
        user_where = ""
        if filters.assignee_id is not None:
            user_where = " AND u.id = :assignee_id"
            params["assignee_id"] = filters.assignee_id
        rows = await self._rows(
            f"""
            SELECT u.id, u.full_name, u.status = 'active' AS active,
                   count(t.id) FILTER (WHERE {_CREATED}) AS assigned,
                   count(t.id) FILTER (WHERE {_RESOLVED}) AS resolved,
                   {_durations("res", _RES_SECONDS, _RESOLVED)},
                   {_durations("frt", _FRT_SECONDS, _ANSWERED)},
                   {_SLA_COUNTS}
            FROM users u
            LEFT JOIN tickets t
              ON t.organization_id = :org AND t.assignee_id = u.id{ticket_where}
            WHERE u.organization_id = :org{user_where}
              AND EXISTS (SELECT 1 FROM role_permissions rp
                          JOIN permissions p ON p.id = rp.permission_id
                          WHERE rp.role_id = u.role_id AND p.key = 'tickets.read.all')
            GROUP BY u.id, u.full_name, u.status
            ORDER BY u.full_name, u.id
            """,
            params,
        )
        feedback = {
            row["assignee_id"]: row
            for row in await self._rows(
                f"""
                SELECT t.assignee_id, count(*) AS n,
                       count(*) FILTER (WHERE f.rating >= 4) AS satisfied, avg(f.rating) AS mean
                FROM customer_feedback f
                JOIN tickets t ON t.organization_id = :org AND t.id = f.ticket_id
                WHERE f.organization_id = :org AND f.created_at >= :start
                      AND f.created_at < :end AND t.assignee_id IS NOT NULL{ticket_where}
                GROUP BY t.assignee_id
                """,
                params,
            )
        }
        result = []
        for row in rows:
            rated = feedback.get(row["id"])
            csat = (
                _csat(int(rated["n"]), int(rated["satisfied"]), rated["mean"])
                if rated
                else _csat(0, 0, None)
            )
            result.append(
                AgentRow(
                    user_id=row["id"],
                    full_name=row["full_name"],
                    active=bool(row["active"]),
                    assigned=int(row["assigned"]),
                    resolved=int(row["resolved"]),
                    first_response_time=_duration(row, "frt"),
                    resolution_time=_duration(row, "res"),
                    csat=csat,
                    sla=await self._sla_status(row),
                )
            )
        return result


def _buckets(period: Period, granularity: Granularity, timezone: str) -> list[date]:
    """The local days or months that ``period`` touches, in order."""
    zone = ZoneInfo(timezone)
    first = period.start.astimezone(zone).date()
    last = (period.end - timedelta(microseconds=1)).astimezone(zone).date()
    if granularity == "day":
        return [first + timedelta(days=n) for n in range((last - first).days + 1)]
    months, current = [], first.replace(day=1)
    while current <= last:
        months.append(current)
        current = (current + timedelta(days=32)).replace(day=1)
    return months
