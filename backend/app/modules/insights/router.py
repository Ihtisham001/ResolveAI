"""Insights API (P10-T3; FR-9.4, FR-9.6; API_DESIGN.md "Insights"). Admins: ``analytics.view``."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.modules.auth.dependencies import Auth, ClientIp, CurrentContext, TenantDb, require
from app.modules.insights.models import BusinessInsight
from app.modules.insights.schemas import (
    DayRange,
    InsightDetailOut,
    InsightOut,
    InsightRunOut,
    InsightScope,
    InsightStatus,
    InsightStatusUpdate,
)
from app.modules.insights.service import InsightService

router = APIRouter(tags=["insights"], dependencies=[require("analytics.view")])


def get_service(db: TenantDb, context: CurrentContext, auth: Auth, ip: ClientIp) -> InsightService:
    return InsightService(db, context, clock=auth.now, client_ip=ip)


Service = Annotated[InsightService, Depends(get_service)]


def _fields(insight: BusinessInsight, names: dict[uuid.UUID, str]) -> dict[str, object]:
    return {
        "id": insight.id,
        "insight_type": insight.insight_type,
        "metric": insight.metric,
        "scope": InsightScope(
            category_id=insight.category_id,
            category_name=names.get(insight.category_id) if insight.category_id else None,
        ),
        "current_period": DayRange(start=insight.current_start, end=insight.current_end),
        "baseline_period": DayRange(start=insight.baseline_start, end=insight.baseline_end),
        "current_value": insight.current_value,
        "baseline_value": insight.baseline_value,
        "change_pct": insight.change_pct,
        "score": insight.score,
        "narrative": insight.narrative,
        "narrative_source": insight.narrative_source,
        "detector_version": insight.detector_version,
        "status": insight.status,
        "created_at": insight.created_at,
        "updated_at": insight.updated_at,
    }


async def _detail(service: InsightService, insight: BusinessInsight) -> InsightDetailOut:
    return InsightDetailOut.model_validate(
        _fields(insight, await service.category_names()) | {"evidence": insight.evidence}
    )


@router.get(
    "/insights",
    response_model=list[InsightOut],
    summary="Insights, newest window first (at most 200)",
)
async def list_insights(
    service: Service, status: Annotated[InsightStatus | None, Query()] = None
) -> list[InsightOut]:
    names = await service.category_names()
    return [InsightOut.model_validate(_fields(i, names)) for i in await service.list(status)]


@router.get(
    "/insights/{insight_id}",
    response_model=InsightDetailOut,
    summary="One insight with its evidence",
)
async def get_insight(insight_id: uuid.UUID, service: Service) -> InsightDetailOut:
    return await _detail(service, await service.get(insight_id))


@router.post(
    "/insights/{insight_id}/status",
    response_model=InsightDetailOut,
    summary="Acknowledge, dismiss or reopen an insight (audit-logged)",
)
async def set_status(
    insight_id: uuid.UUID, body: InsightStatusUpdate, service: Service
) -> InsightDetailOut:
    return await _detail(service, await service.set_status(insight_id, body.status))


@router.post(
    "/insights/run",
    response_model=InsightRunOut,
    summary="Rebuild metrics and run the detectors now (once per 10 minutes)",
)
async def run(service: Service) -> InsightRunOut:
    summary = await service.run()
    return InsightRunOut(
        last_day=summary.last_day,
        metric_rows=summary.metric_rows,
        insights_stored=summary.insights_stored,
    )
