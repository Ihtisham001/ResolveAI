"""In-app notifications (P4-T4, FR-2.13; API_DESIGN.md §2 "Notifications").

Staff only (``tickets.read.all``): every notification type today points to a ticket in the staff
workspace. A caller only ever sees and changes their own notifications.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.pagination import Page, PageParams, page_params
from app.modules.auth.dependencies import Auth, CurrentContext, TenantDb, require
from app.modules.notifications.schemas import MarkRead, NotificationOut, UnreadCount
from app.modules.notifications.service import NotificationService

router = APIRouter(tags=["notifications"], dependencies=[require("tickets.read.all")])


def get_service(db: TenantDb, context: CurrentContext, auth: Auth) -> NotificationService:
    return NotificationService(db, context, clock=auth.now)


Service = Annotated[NotificationService, Depends(get_service)]
Paging = Annotated[PageParams, Depends(page_params)]


@router.get(
    "/notifications",
    response_model=Page[NotificationOut],
    summary="The caller's notifications, newest first",
)
async def list_notifications(
    service: Service,
    paging: Paging,
    unread: Annotated[bool, Query(description="Only unread notifications")] = False,
) -> Page[NotificationOut]:
    items, next_cursor = await service.page(
        unread_only=unread, limit=paging.limit, after=paging.after
    )
    return Page[NotificationOut](items=items, next_cursor=next_cursor)


@router.get(
    "/notifications/unread-count",
    response_model=UnreadCount,
    summary="How many of the caller's notifications are unread",
)
async def unread_count(service: Service) -> UnreadCount:
    return UnreadCount(unread=await service.unread_count())


@router.post(
    "/notifications/read",
    response_model=UnreadCount,
    summary="Mark the caller's notifications read (listed ids, or all); returns the unread count",
)
async def mark_read(body: MarkRead, service: Service) -> UnreadCount:
    return UnreadCount(unread=await service.mark_read(None if body.all else body.ids))
