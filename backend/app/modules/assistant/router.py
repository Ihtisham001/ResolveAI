"""Reply suggestion routes (P7-T5; FR-6.4 to FR-6.7; API_DESIGN "Knowledge base & RAG").

Staff with ``ai.suggest_reply``, ``tickets.read.all`` and ``kb.read``. A suggestion is a draft for
the agent: the assistant never sends a message. Sending stays the composer's explicit action; the
agent then records whether the draft was used (with the sent message) or discarded.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status

from app.modules.assistant.schemas import ReplySuggestion, SuggestionDecision
from app.modules.assistant.service import ReplyAssistant
from app.modules.auth.dependencies import CurrentContext, TenantDb, require

router = APIRouter(tags=["assistant"])

ASSIST = require("ai.suggest_reply", "tickets.read.all", "kb.read")


def get_assistant(db: TenantDb, context: CurrentContext, request: Request) -> ReplyAssistant:
    return ReplyAssistant(
        db, context, embedder=request.app.state.query_embedder, llm=request.app.state.llm
    )


Assistant = Annotated[ReplyAssistant, Depends(get_assistant)]


@router.post(
    "/tickets/{ticket_id}/reply-suggestions",
    response_model=ReplySuggestion,
    status_code=status.HTTP_201_CREATED,
    dependencies=[ASSIST],
    summary="Draft a reply from the knowledge base (never sent; stored for audit)",
)
async def suggest_reply(ticket_id: uuid.UUID, assistant: Assistant) -> ReplySuggestion:
    return await assistant.suggest(ticket_id)


@router.get(
    "/reply-suggestions/{suggestion_id}",
    response_model=ReplySuggestion,
    dependencies=[ASSIST],
    summary="A stored reply suggestion",
)
async def get_suggestion(suggestion_id: uuid.UUID, assistant: Assistant) -> ReplySuggestion:
    return await assistant.get(suggestion_id)


@router.post(
    "/reply-suggestions/{suggestion_id}/decision",
    response_model=ReplySuggestion,
    dependencies=[ASSIST],
    summary="Record what the agent did with the draft: used (with the sent reply) or discarded",
)
async def decide_suggestion(
    suggestion_id: uuid.UUID, body: SuggestionDecision, assistant: Assistant
) -> ReplySuggestion:
    return await assistant.decide(suggestion_id, body.status, body.message_id)
