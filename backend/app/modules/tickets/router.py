"""Ticket API (P3-T3; API_DESIGN.md §2 "Tickets").

Two routers with one permission per route (D-P3T3-1):

* ``portal_router`` (``/portal/...``): customers, scoped to their own tickets and public
  messages. Customer response models have no internal fields.
* ``router`` (``/tickets``, ``/ticket-categories``): staff. Changes to a ticket need
  ``If-Match`` with the version from the ticket's ``ETag`` (D-P3T3-3): 428 without it, 409 when
  the ticket changed meanwhile.

The organisation always comes from the access token. Tickets of other organisations, and other
customers' tickets, answer 404 like missing ones.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Response, status
from pydantic import AwareDatetime

from app.core.pagination import Page, PageParams, page_params
from app.modules.auth.dependencies import Auth, CurrentContext, TenantDb, require
from app.modules.tickets import views
from app.modules.tickets.errors import InvalidIfMatchError, PreconditionRequiredError
from app.modules.tickets.models import Ticket
from app.modules.tickets.repository import TicketFilters
from app.modules.tickets.schemas import (
    Assignment,
    CategoryCreate,
    CategoryOut,
    CategoryRef,
    CategoryUpdate,
    CustomerMessage,
    CustomerReply,
    CustomerStatus,
    CustomerTicket,
    CustomerTicketSummary,
    Escalation,
    Priority,
    Reference,
    Reopen,
    StaffMessage,
    StaffMessageCreate,
    StaffTicket,
    StaffTicketSummary,
    Status,
    StatusChange,
    TicketCreate,
    TicketEventOut,
    TicketUpdate,
)
from app.modules.tickets.search import (
    DEFAULT_LIMIT,
    DEFAULT_SORT,
    CursorParam,
    CustomerSort,
    LimitParam,
    ListParams,
    SearchText,
    StaffSort,
    build_list_params,
)
from app.modules.tickets.service import TicketService

router = APIRouter(tags=["tickets"])
portal_router = APIRouter(prefix="/portal", tags=["portal"])


def get_service(db: TenantDb, context: CurrentContext, auth: Auth) -> TicketService:
    return TicketService(db, context, clock=auth.now)


Service = Annotated[TicketService, Depends(get_service)]
Paging = Annotated[PageParams, Depends(page_params)]

# P3-T4 list parameters, shared by the staff and customer lists (sort allowlists differ).
Q = Annotated[
    SearchText | None,
    Query(description="Words in the subject or description, a fuzzy subject match, or a "
                      "reference (2-200 characters)"),
]  # fmt: skip
CreatedFrom = Annotated[AwareDatetime | None, Query(description="Created at or after")]
CreatedTo = Annotated[AwareDatetime | None, Query(description="Created before")]
UpdatedFrom = Annotated[AwareDatetime | None, Query(description="Updated at or after")]
UpdatedTo = Annotated[AwareDatetime | None, Query(description="Updated before")]


def staff_list_params(
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
    q: Q = None,
    created_from: CreatedFrom = None,
    created_to: CreatedTo = None,
    updated_from: UpdatedFrom = None,
    updated_to: UpdatedTo = None,
    sort: Annotated[StaffSort, Query()] = DEFAULT_SORT,
) -> ListParams:
    return build_list_params(
        q=q, created_from=created_from, created_to=created_to, updated_from=updated_from,
        updated_to=updated_to, sort=sort, limit=limit, cursor=cursor,
    )  # fmt: skip


def customer_list_params(
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
    q: Q = None,
    created_from: CreatedFrom = None,
    created_to: CreatedTo = None,
    updated_from: UpdatedFrom = None,
    updated_to: UpdatedTo = None,
    sort: Annotated[CustomerSort, Query()] = DEFAULT_SORT,
) -> ListParams:
    return build_list_params(
        q=q, created_from=created_from, created_to=created_to, updated_from=updated_from,
        updated_to=updated_to, sort=sort, limit=limit, cursor=cursor,
    )  # fmt: skip


StaffListParams = Annotated[ListParams, Depends(staff_list_params)]
CustomerListParams = Annotated[ListParams, Depends(customer_list_params)]


def expected_version(
    if_match: Annotated[str | None, Header(max_length=40)] = None,
) -> int:
    """The version in ``If-Match`` (``"3"``; a weak ``W/"3"`` or bare ``3`` is accepted too)."""
    if if_match is None:
        raise PreconditionRequiredError()
    value = if_match.strip().removeprefix("W/").strip('"')
    if not value.isascii() or not value.isdigit() or len(value) > 9:
        raise InvalidIfMatchError()
    return int(value)


ExpectedVersion = Annotated[int, Depends(expected_version)]


def etag(response: Response, ticket: Ticket) -> None:
    response.headers["ETag"] = f'"{ticket.version}"'


async def _staff_ticket(service: TicketService, ticket: Ticket, response: Response) -> StaffTicket:
    etag(response, ticket)
    return views.staff_ticket(ticket, await service.names(tickets=[ticket]))


async def _customer_ticket(service: TicketService, ticket: Ticket) -> CustomerTicket:
    return views.customer_ticket(
        ticket,
        await service.names(tickets=[ticket]),
        window_days=await service.reopen_window_days(),
        now=service.now,
    )


# ======================================================================== customer portal


@portal_router.post(
    "/tickets",
    status_code=status.HTTP_201_CREATED,
    response_model=CustomerTicket,
    dependencies=[require("tickets.create")],
    summary="Create a ticket (FR-2.1, US-C2)",
)
async def create_ticket(body: TicketCreate, service: Service) -> CustomerTicket:
    ticket = await service.create(
        subject=body.subject, description=body.description, category_id=body.category_id
    )
    return await _customer_ticket(service, ticket)


@portal_router.get(
    "/tickets",
    response_model=Page[CustomerTicketSummary],
    dependencies=[require("tickets.read.own")],
    summary="My tickets: search, date ranges and sorting; newest first by default (US-C3)",
)
async def list_my_tickets(
    service: Service,
    params: CustomerListParams,
    ticket_status: Annotated[list[CustomerStatus] | None, Query(alias="status")] = None,
    reference: Annotated[Reference | None, Query()] = None,
) -> Page[CustomerTicketSummary]:
    result = await service.customer_page(
        statuses=tuple(ticket_status or ()), reference=reference, params=params
    )
    names = await service.names(tickets=result.tickets)
    return Page[CustomerTicketSummary](
        items=[views.customer_summary(ticket, names) for ticket in result.tickets],
        next_cursor=result.next_cursor,
    )


@portal_router.get(
    "/tickets/{ticket_id}",
    response_model=CustomerTicket,
    dependencies=[require("tickets.read.own")],
    summary="One of my tickets",
)
async def get_my_ticket(ticket_id: uuid.UUID, service: Service) -> CustomerTicket:
    return await _customer_ticket(service, await service.customer_ticket(ticket_id))


@portal_router.get(
    "/tickets/{ticket_id}/messages",
    response_model=Page[CustomerMessage],
    dependencies=[require("tickets.read.own")],
    summary="The public conversation, oldest first (US-C4)",
)
async def list_my_messages(
    ticket_id: uuid.UUID, service: Service, paging: Paging
) -> Page[CustomerMessage]:
    messages, cursor = await service.customer_messages(
        ticket_id, limit=paging.limit, after=paging.after
    )
    names = await service.names(
        user_ids={m.author_user_id for m in messages if m.author_user_id is not None}
    )
    return Page[CustomerMessage](
        items=[views.customer_message(message, names) for message in messages],
        next_cursor=cursor,
    )


@portal_router.post(
    "/tickets/{ticket_id}/messages",
    status_code=status.HTTP_201_CREATED,
    response_model=CustomerMessage,
    dependencies=[require("tickets.read.own")],
    summary="Reply to my ticket (US-C4)",
)
async def reply_to_my_ticket(
    ticket_id: uuid.UUID, body: CustomerReply, service: Service
) -> CustomerMessage:
    message = await service.customer_reply(ticket_id, body=body.body)
    names = await service.names(
        user_ids={message.author_user_id} if message.author_user_id else set()
    )
    return views.customer_message(message, names)


@portal_router.post(
    "/tickets/{ticket_id}/reopen",
    response_model=CustomerTicket,
    dependencies=[require("tickets.read.own")],
    summary="Reopen a resolved ticket within the reopen window (US-C5)",
)
async def reopen_my_ticket(ticket_id: uuid.UUID, body: Reopen, service: Service) -> CustomerTicket:
    return await _customer_ticket(service, await service.reopen(ticket_id, message=body.message))


@portal_router.post(
    "/tickets/{ticket_id}/close",
    response_model=CustomerTicket,
    dependencies=[require("tickets.read.own")],
    summary="Confirm a resolved ticket and close it",
)
async def close_my_ticket(ticket_id: uuid.UUID, service: Service) -> CustomerTicket:
    return await _customer_ticket(service, await service.customer_close(ticket_id))


@portal_router.get(
    "/categories",
    response_model=list[CategoryRef],
    dependencies=[require("tickets.create")],
    summary="Active categories for the create form",
)
async def list_portal_categories(service: Service) -> list[CategoryRef]:
    return [
        CategoryRef(id=category.id, key=category.key, name=category.name)
        for category in await service.categories(active_only=True)
    ]


# ================================================================================ staff


@router.get(
    "/tickets",
    response_model=Page[StaffTicketSummary],
    dependencies=[require("tickets.read.all")],
    summary="The organisation's tickets: filters, search, date ranges and sorting",
)
async def list_tickets(
    service: Service,
    context: CurrentContext,
    params: StaffListParams,
    ticket_status: Annotated[list[Status] | None, Query(alias="status")] = None,
    priority: Annotated[list[Priority] | None, Query()] = None,
    category_id: Annotated[uuid.UUID | None, Query()] = None,
    assignee_id: Annotated[
        uuid.UUID | Literal["me", "none"] | None,
        Query(description='A user id, "me" or "none" (unassigned)'),
    ] = None,
    customer_id: Annotated[uuid.UUID | None, Query()] = None,
    reference: Annotated[Reference | None, Query()] = None,
) -> Page[StaffTicketSummary]:
    filters = TicketFilters(
        statuses=tuple(ticket_status or ()),
        priorities=tuple(priority or ()),
        category_id=category_id,
        assignee_id=context.user_id if assignee_id == "me" else (
            assignee_id if isinstance(assignee_id, uuid.UUID) else None
        ),
        unassigned=assignee_id == "none",
        customer_id=customer_id,
        reference=reference,
    )  # fmt: skip
    result = await service.staff_page(filters, params)
    names = await service.names(tickets=result.tickets)
    return Page[StaffTicketSummary](
        items=[views.staff_summary(ticket, names) for ticket in result.tickets],
        next_cursor=result.next_cursor,
    )


@router.get(
    "/tickets/{ticket_id}",
    response_model=StaffTicket,
    dependencies=[require("tickets.read.all")],
    summary="A ticket (ETag: its version)",
)
async def get_ticket(ticket_id: uuid.UUID, service: Service, response: Response) -> StaffTicket:
    return await _staff_ticket(service, await service.staff_ticket(ticket_id), response)


@router.patch(
    "/tickets/{ticket_id}",
    response_model=StaffTicket,
    dependencies=[require("tickets.update")],
    summary="Change priority and/or category (If-Match required)",
)
async def update_ticket(
    ticket_id: uuid.UUID,
    body: TicketUpdate,
    version: ExpectedVersion,
    service: Service,
    response: Response,
) -> StaffTicket:
    changes = body.model_dump(include=body.model_fields_set)
    ticket = await service.update(ticket_id, version, changes=changes)
    return await _staff_ticket(service, ticket, response)


@router.post(
    "/tickets/{ticket_id}/status",
    response_model=StaffTicket,
    dependencies=[require("tickets.update")],
    summary="Change status along the transition table (FR-2.3; If-Match required)",
)
async def change_ticket_status(
    ticket_id: uuid.UUID,
    body: StatusChange,
    version: ExpectedVersion,
    service: Service,
    response: Response,
) -> StaffTicket:
    ticket = await service.change_status(ticket_id, version, target=body.status, reason=body.reason)
    return await _staff_ticket(service, ticket, response)


@router.post(
    "/tickets/{ticket_id}/assign",
    response_model=StaffTicket,
    dependencies=[require("tickets.assign.self")],
    summary="Assign, reassign or unassign (FR-2.8; others need tickets.assign.any)",
)
async def assign_ticket(
    ticket_id: uuid.UUID,
    body: Assignment,
    version: ExpectedVersion,
    service: Service,
    context: CurrentContext,
    response: Response,
) -> StaffTicket:
    assignee = context.user_id if body.assignee_id == "me" else body.assignee_id
    assert not isinstance(assignee, str)  # noqa: S101 - "me" was resolved above
    ticket = await service.assign(ticket_id, version, assignee=assignee)
    return await _staff_ticket(service, ticket, response)


@router.post(
    "/tickets/{ticket_id}/escalate",
    response_model=StaffTicket,
    dependencies=[require("tickets.escalate")],
    summary="Escalate with a reason; notifies admins (FR-2.9; If-Match required)",
)
async def escalate_ticket(
    ticket_id: uuid.UUID,
    body: Escalation,
    version: ExpectedVersion,
    service: Service,
    response: Response,
) -> StaffTicket:
    ticket = await service.escalate(ticket_id, version, reason=body.reason)
    return await _staff_ticket(service, ticket, response)


@router.get(
    "/tickets/{ticket_id}/messages",
    response_model=Page[StaffMessage],
    dependencies=[require("tickets.read.all")],
    summary="Conversation and internal notes, oldest first",
)
async def list_messages(
    ticket_id: uuid.UUID, service: Service, paging: Paging
) -> Page[StaffMessage]:
    messages, cursor = await service.staff_messages(
        ticket_id, limit=paging.limit, after=paging.after
    )
    names = await service.names(
        user_ids={m.author_user_id for m in messages if m.author_user_id is not None}
    )
    return Page[StaffMessage](
        items=[views.staff_message(message, names) for message in messages], next_cursor=cursor
    )


@router.post(
    "/tickets/{ticket_id}/messages",
    status_code=status.HTTP_201_CREATED,
    response_model=StaffMessage,
    dependencies=[require("tickets.update")],
    summary="Public reply, or internal note (needs messages.internal)",
)
async def add_message(
    ticket_id: uuid.UUID, body: StaffMessageCreate, service: Service
) -> StaffMessage:
    message = await service.staff_message(ticket_id, body=body.body, visibility=body.visibility)
    names = await service.names(
        user_ids={message.author_user_id} if message.author_user_id else set()
    )
    return views.staff_message(message, names)


@router.get(
    "/tickets/{ticket_id}/events",
    response_model=Page[TicketEventOut],
    dependencies=[require("tickets.read.all")],
    summary="The ticket's history, oldest first (FR-2.6)",
)
async def list_events(
    ticket_id: uuid.UUID, service: Service, paging: Paging
) -> Page[TicketEventOut]:
    events, cursor = await service.events(ticket_id, limit=paging.limit, after=paging.after)
    names = await service.names(
        user_ids={e.actor_user_id for e in events if e.actor_user_id is not None}
    )
    return Page[TicketEventOut](
        items=[views.event_out(event, names) for event in events], next_cursor=cursor
    )


# ------------------------------------------------------------------------- categories


@router.get(
    "/ticket-categories",
    response_model=list[CategoryOut],
    dependencies=[require("tickets.read.all")],
    summary="All categories, including inactive ones",
)
async def list_categories(service: Service) -> list[CategoryOut]:
    return [views.category_out(c) for c in await service.categories(active_only=False)]


@router.post(
    "/ticket-categories",
    status_code=status.HTTP_201_CREATED,
    response_model=CategoryOut,
    dependencies=[require("settings.manage")],
    summary="Create a category",
)
async def create_category(body: CategoryCreate, service: Service) -> CategoryOut:
    return views.category_out(await service.create_category(key=body.key, name=body.name))


@router.patch(
    "/ticket-categories/{category_id}",
    response_model=CategoryOut,
    dependencies=[require("settings.manage")],
    summary="Rename, deactivate or reactivate a category (its key never changes)",
)
async def update_category(
    category_id: uuid.UUID, body: CategoryUpdate, service: Service
) -> CategoryOut:
    category = await service.update_category(category_id, name=body.name, is_active=body.is_active)
    return views.category_out(category)
