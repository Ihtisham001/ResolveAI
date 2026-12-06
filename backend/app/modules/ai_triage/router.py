"""AI triage routes (P5-T8, API_DESIGN "AI triage"): analyses, re-runs, apply, AI settings.

Staff only. Reading an analysis needs ``ai.view`` and ``tickets.read.all``; re-running or applying
one also needs ``tickets.update``. AI settings belong to the organisation (``settings.manage``).
Customers never see analyses.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.modules.ai_triage.queue import enqueue_analysis
from app.modules.ai_triage.schemas import (
    AiSettings,
    AiSettingsUpdate,
    ApplyAnalysis,
    RerunQueued,
    TicketAiAnalyses,
)
from app.modules.ai_triage.views import AnalysisReader
from app.modules.auth.dependencies import CurrentContext, TenantDb, require
from app.modules.tickets.router import ExpectedVersion, Service, _staff_ticket
from app.modules.tickets.schemas import StaffTicket

router = APIRouter(tags=["ai"])

READ = require("ai.view", "tickets.read.all")
CHANGE = require("ai.view", "tickets.read.all", "tickets.update")


def get_reader(db: TenantDb, context: CurrentContext) -> AnalysisReader:
    return AnalysisReader(db, context)


Reader = Annotated[AnalysisReader, Depends(get_reader)]


@router.get(
    "/tickets/{ticket_id}/ai-analysis",
    response_model=TicketAiAnalyses,
    dependencies=[READ],
    summary="The ticket's latest analysis (every analysis with ?all=true)",
)
async def get_ai_analysis(
    ticket_id: uuid.UUID,
    reader: Reader,
    all_runs: Annotated[bool, Query(alias="all")] = False,
) -> TicketAiAnalyses:
    return await reader.analyses(ticket_id, history=all_runs)


@router.post(
    "/tickets/{ticket_id}/ai-analysis/rerun",
    response_model=RerunQueued,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[CHANGE],
    summary="Queue a new analysis of the ticket (kept alongside earlier ones)",
)
async def rerun_ai_analysis(
    ticket_id: uuid.UUID, reader: Reader, context: CurrentContext, request: Request
) -> RerunQueued:
    await reader.analyses(ticket_id, history=False)  # 404 for a ticket not visible here
    queued = await enqueue_analysis(
        request.app.state.queue, context.organization_id, ticket_id, reason="manual"
    )
    return RerunQueued(queued=queued)


@router.post(
    "/tickets/{ticket_id}/ai-analysis/apply",
    response_model=StaffTicket,
    dependencies=[CHANGE],
    summary="Accept an analysis's suggested category (If-Match required; recorded as an event)",
)
async def apply_ai_analysis(
    ticket_id: uuid.UUID,
    body: ApplyAnalysis,
    version: ExpectedVersion,
    reader: Reader,
    service: Service,
    response: Response,
) -> StaffTicket:
    label = await reader.analysis_category_label(ticket_id, body.analysis_id)
    ticket = await service.apply_ai_category(
        ticket_id, version, label=label, analysis_id=body.analysis_id
    )
    return await _staff_ticket(service, ticket, response)


@router.get(
    "/ai-settings",
    response_model=AiSettings,
    dependencies=[require("settings.manage")],
    summary="The organisation's AI triage settings",
)
async def get_ai_settings(reader: Reader) -> AiSettings:
    return await reader.settings()


@router.patch(
    "/ai-settings",
    response_model=AiSettings,
    dependencies=[require("settings.manage")],
    summary="Change auto-apply, the confidence threshold and/or the duplicate settings",
)
async def update_ai_settings(body: AiSettingsUpdate, reader: Reader) -> AiSettings:
    return await reader.update_settings(body.model_dump(include=body.model_fields_set))
