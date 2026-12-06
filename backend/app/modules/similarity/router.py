"""Similar tickets and ticket links (P6-T3, FR-5.2 to FR-5.4, API_DESIGN "AI triage & similarity").

Staff only. Similar tickets need ``ai.view`` and ``tickets.read.all``; reading a ticket's links
needs ``tickets.read.all``; confirming or rejecting a link also needs ``tickets.update``. Linking
never closes, merges or deletes a ticket.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.modules.auth.dependencies import CurrentContext, TenantDb, require
from app.modules.similarity.schemas import (
    CreateLink,
    RejectLink,
    SimilarTickets,
    TicketLinkOut,
    TicketLinks,
)
from app.modules.similarity.views import DEFAULT_LIMIT, MAX_LIMIT, SimilarityReader

router = APIRouter(tags=["similarity"])

SIMILAR = require("ai.view", "tickets.read.all")
READ = require("tickets.read.all")
CHANGE = require("tickets.read.all", "tickets.update")


def get_reader(db: TenantDb, context: CurrentContext) -> SimilarityReader:
    return SimilarityReader(db, context)


Reader = Annotated[SimilarityReader, Depends(get_reader)]


@router.get(
    "/tickets/{ticket_id}/similar",
    response_model=SimilarTickets,
    dependencies=[SIMILAR],
    summary="The organisation's most similar tickets, with possible-duplicate hints",
)
async def get_similar(
    ticket_id: uuid.UUID,
    reader: Reader,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> SimilarTickets:
    return await reader.similar(ticket_id, limit)


@router.get(
    "/tickets/{ticket_id}/links",
    response_model=TicketLinks,
    dependencies=[READ],
    summary="The ticket's confirmed links (duplicate or related), newest first",
)
async def list_links(ticket_id: uuid.UUID, reader: Reader) -> TicketLinks:
    return TicketLinks(ticket_id=ticket_id, items=await reader.links(ticket_id))


@router.post(
    "/tickets/{ticket_id}/links",
    response_model=TicketLinkOut,
    dependencies=[CHANGE],
    summary="Link two tickets (recorded on both; neither is closed, merged or deleted)",
)
async def create_link(ticket_id: uuid.UUID, body: CreateLink, reader: Reader) -> TicketLinkOut:
    return await reader.confirm(ticket_id, body)


@router.post(
    "/tickets/{ticket_id}/links/reject",
    response_model=TicketLinkOut,
    dependencies=[CHANGE],
    summary="Not linked: reject a duplicate suggestion, or remove a confirmed link",
)
async def reject_link(ticket_id: uuid.UUID, body: RejectLink, reader: Reader) -> TicketLinkOut:
    return await reader.reject(ticket_id, body.target_ticket_id, body.link_type)
