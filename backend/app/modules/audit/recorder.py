"""Append an audit event inside the caller's transaction (it commits or rolls back with the change
it describes). ``details`` must never hold credentials, tokens or message bodies; the database
rejects credential-like keys as a backstop."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.client_ip import parse_ip
from app.core.ids import uuid7
from app.modules.audit.models import AuditLog


def record_audit(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID,
    client_ip: str | None,
    now: datetime,
    **details: Any,
) -> None:
    session.add(
        AuditLog(
            id=uuid7(),
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            ip=parse_ip(client_ip),
            details=details,
            created_at=now,
        )
    )
