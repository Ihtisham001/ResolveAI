"""AI triage routes (P5-T8, API_DESIGN "AI triage"): analyses, re-runs, apply, AI settings.

Staff only. Reading an analysis needs ``ai.view`` and ``tickets.read.all``; re-running or applying
one also needs ``tickets.update``. AI settings belong to the organisation (``settings.manage``).
Customers never see analyses.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.core.errors import ConflictError, NotFoundError
from app.modules.ai_triage.queue import enqueue_analysis
from app.modules.ai_triage.schemas import (
    AiSettings,
    AiSettingsUpdate,
    ApplyAnalysis,
    ApplyPriority,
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


@router.post(
    "/tickets/{ticket_id}/ai-analysis/apply-priority",
    response_model=StaffTicket,
    dependencies=[CHANGE],
    summary="Accept the recommended priority (If-Match required; recorded with its reasons)",
)
async def apply_ai_priority(
    ticket_id: uuid.UUID,
    body: ApplyPriority,
    version: ExpectedVersion,
    reader: Reader,
    service: Service,
    response: Response,
) -> StaffTicket:
    current = await reader.priority(ticket_id)  # 404 for a ticket not visible here
    if current is None:
        raise NotFoundError()  # not analysed yet: there is nothing to accept
    if current.analysis_id != body.analysis_id:
        raise ConflictError("A newer analysis exists. Reload the ticket to see its recommendation.")
    if current.level != body.level:
        raise ConflictError("The recommendation has changed. Reload the ticket to see it.")
    ticket = await service.apply_ai_priority(
        ticket_id,
        version,
        level=current.level,
        metadata={
            "analysis_id": str(current.analysis_id),
            "rules_version": current.rules_version,
            "score": current.score,
            "reasons": [r.model_dump() for r in current.reasons],
        },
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
