"""In-app notifications for their recipient (P4-T4, FR-2.13).

The ticket service writes them (assignment, customer reply, escalation). Here a user reads and
marks read only their own: every query filters on the caller's ``user_id`` (RLS keeps rows inside
the organisation underneath). Payloads hold identifiers; names are looked up when read.
"""

import uuid
from collections.abc import Callable, Sequence
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import TenantContext
from app.modules.notifications.models import Notification
from app.modules.notifications.repository import NotificationRepository
from app.modules.notifications.schemas import ActorRef, NotificationOut
from app.modules.users.repository import UserRepository


def _uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


class NotificationService:
    def __init__(
        self, session: AsyncSession, context: TenantContext, *, clock: Callable[[], datetime]
    ) -> None:
        self._context = context
        self._clock = clock
        self._notifications = NotificationRepository(session, context)
        self._users = UserRepository(session, context)

    async def page(
        self, *, unread_only: bool, limit: int, after: uuid.UUID | None
    ) -> tuple[list[NotificationOut], str | None]:
        rows = await self._notifications.page(
            self._context.user_id, unread_only=unread_only, limit=limit, after=after
        )
        more = len(rows) > limit
        rows = rows[:limit]
        items = await self._out(rows)
        return items, (str(rows[-1].id) if more and rows else None)

    async def unread_count(self) -> int:
        return await self._notifications.unread_count(self._context.user_id)

    async def mark_read(self, ids: Sequence[uuid.UUID] | None) -> int:
        await self._notifications.mark_read(self._context.user_id, ids, now=self._clock())
        return await self.unread_count()

    async def _out(self, rows: Sequence[Notification]) -> list[NotificationOut]:
        actors = {
            actor for row in rows if (actor := _uuid(row.payload.get("actor_user_id"))) is not None
        }
        names = await self._users.names_by_id(actors)
        items = []
        for row in rows:
            ticket_id = _uuid(row.payload.get("ticket_id"))
            if ticket_id is None:
                continue  # every writer sets it; a malformed row is skipped, not an error
            actor = _uuid(row.payload.get("actor_user_id"))
            items.append(
                NotificationOut(
                    id=row.id,
                    type=row.type,  # the table's check constraint keeps it a known type
                    ticket_id=ticket_id,
                    reference=str(row.payload.get("reference", "")),
                    actor=ActorRef(id=actor, full_name=names[actor])
                    if actor is not None and actor in names
                    else None,
                    read_at=row.read_at,
                    created_at=row.created_at,
                )
            )
        return items
