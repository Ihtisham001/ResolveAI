"""Organisation-scoped notifications: written by the ticket service (P3-T3), read and marked
read by their recipient (P4-T4). Every read or change here is for one ``user_id``: RLS keeps
rows inside the organisation, and this filter keeps them with their recipient."""

import uuid
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, update

from app.core.ids import uuid7
from app.core.repository import TenantRepository
from app.modules.notifications.models import Notification
from app.modules.tickets.models import NOTIFICATION_TYPES


class NotificationRepository(TenantRepository[Notification]):
    model = Notification

    def notify(
        self, user_ids: Iterable[uuid.UUID], notification_type: str, payload: dict[str, Any]
    ) -> list[Notification]:
        """One notification per distinct recipient, in the caller's transaction.

        ``payload`` holds identifiers and short labels only (ticket id and reference, the
        actor), never message bodies: a notification is a pointer to the ticket.
        """
        if notification_type not in NOTIFICATION_TYPES:
            raise ValueError(f"unknown notification type: {notification_type!r}")
        return [
            self.add(Notification(id=uuid7(), user_id=user_id, type=notification_type,
                                  payload=dict(payload)))
            for user_id in dict.fromkeys(user_ids)
        ]  # fmt: skip

    async def page(
        self, user_id: uuid.UUID, *, unread_only: bool, limit: int, after: uuid.UUID | None
    ) -> Sequence[Notification]:
        """The user's notifications, newest first; one extra row tells if there is more."""
        statement = self._select().where(Notification.user_id == user_id)
        if unread_only:
            statement = statement.where(Notification.read_at.is_(None))
        if after is not None:
            statement = statement.where(Notification.id < after)
        return await self._all(statement.order_by(Notification.id.desc()).limit(limit + 1))

    async def unread_count(self, user_id: uuid.UUID) -> int:
        statement = (
            self._select()
            .where(Notification.user_id == user_id, Notification.read_at.is_(None))
            .with_only_columns(func.count())
        )
        return int((await self._session.execute(statement)).scalar_one())

    async def mark_read(
        self, user_id: uuid.UUID, ids: Sequence[uuid.UUID] | None, *, now: datetime
    ) -> None:
        """Mark the user's unread notifications read: these ids, or all of them (None).

        Ids that are not the user's unread notifications are ignored, so the call reveals
        nothing about other users' rows.
        """
        statement = update(Notification).where(
            Notification.organization_id == self.context.organization_id,
            Notification.user_id == user_id,
            Notification.read_at.is_(None),
        )
        if ids is not None:
            statement = statement.where(Notification.id.in_(ids))
        await self._session.execute(statement.values(read_at=now))
