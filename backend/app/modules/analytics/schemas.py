"""Analytics API responses (P8-T2). Shapes mirror ``metrics``; rates carry their counts."""

import uuid
from datetime import date, datetime

from pydantic import BaseModel

from app.modules.analytics import metrics as m


class PeriodOut(BaseModel):
    first_day: date
    last_day: date  # inclusive, local
    start: datetime  # UTC bounds actually queried: [start, end)
    end: datetime


class RateOut(BaseModel):
    numerator: int
    denominator: int
    value: float | None  # None when the denominator is 0

    @classmethod
    def of(cls, rate: m.Rate) -> "RateOut":
        return cls(numerator=rate.numerator, denominator=rate.denominator, value=rate.value)


class DurationOut(BaseModel):
    count: int
    mean_seconds: float | None
    median_seconds: float | None

    @classmethod
    def of(cls, duration: m.Duration) -> "DurationOut":
        return cls(
            count=duration.count,
            mean_seconds=duration.mean_seconds,
            median_seconds=duration.median_seconds,
        )


class CsatOut(BaseModel):
    responses: int
    satisfied: int
    satisfied_rate: float | None
    mean_rating: float | None

    @classmethod
    def of(cls, csat: m.Csat) -> "CsatOut":
        return cls(
            responses=csat.responses,
            satisfied=csat.satisfied,
            satisfied_rate=csat.satisfied_rate,
            mean_rating=csat.mean_rating,
        )


class SlaOut(BaseModel):
    """D-P9T2-2: share of the targets due in the period that were met; null when unavailable."""

    available: bool
    reason: str | None
    first_response: RateOut | None
    resolution: RateOut | None

    @classmethod
    def of(cls, sla: m.SlaStatus) -> "SlaOut":
        return cls(
            available=sla.available,
            reason=sla.reason,
            first_response=RateOut.of(sla.first_response) if sla.first_response else None,
            resolution=RateOut.of(sla.resolution) if sla.resolution else None,
        )


class SummaryMetrics(BaseModel):
    total_tickets: int
    open_tickets: int
    resolved_tickets: int
    resolution_rate: RateOut
    resolution_time: DurationOut
    first_response_time: DurationOut
    unanswered_tickets: int
    escalation_rate: RateOut
    reopen_rate: RateOut
    csat: CsatOut

    @classmethod
    def of(cls, s: m.Summary) -> "SummaryMetrics":
        return cls(
            total_tickets=s.total_tickets,
            open_tickets=s.open_tickets,
            resolved_tickets=s.resolved_tickets,
            resolution_rate=RateOut.of(s.resolution_rate),
            resolution_time=DurationOut.of(s.resolution_time),
            first_response_time=DurationOut.of(s.first_response_time),
            unanswered_tickets=s.unanswered_tickets,
            escalation_rate=RateOut.of(s.escalation_rate),
            reopen_rate=RateOut.of(s.reopen_rate),
            csat=CsatOut.of(s.csat),
        )


class SummaryOut(BaseModel):
    timezone: str
    period: PeriodOut
    previous_period: PeriodOut
    current: SummaryMetrics
    previous: SummaryMetrics
    sla: SlaOut
    previous_sla: SlaOut


class TrendPointOut(BaseModel):
    bucket: date
    count: int


class TrendOut(BaseModel):
    timezone: str
    period: PeriodOut
    metric: str
    granularity: str
    points: list[TrendPointOut]


class DistributionRowOut(BaseModel):
    key: str
    label: str
    count: int


class DistributionOut(BaseModel):
    timezone: str
    period: PeriodOut
    dimension: str
    rows: list[DistributionRowOut]


class AgentRowOut(BaseModel):
    user_id: uuid.UUID
    full_name: str
    active: bool
    assigned: int
    resolved: int
    first_response_time: DurationOut
    resolution_time: DurationOut
    csat: CsatOut
    sla: SlaOut


class AgentsOut(BaseModel):
    timezone: str
    period: PeriodOut
    rows: list[AgentRowOut]


class SlaReportOut(BaseModel):
    timezone: str
    period: PeriodOut
    sla: SlaOut
