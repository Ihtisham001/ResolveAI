"""Organisation-scoped notification writes (P3-T3). Reading them is Phase 4 (P4-T4)."""

import uuid
from collections.abc import Iterable
from typing import Any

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
