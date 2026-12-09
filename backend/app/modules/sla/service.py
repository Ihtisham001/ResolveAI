"""SLA policies and ticket due times (P9-T1; FR-8.1, FR-8.2).

``sla_columns`` is the one place a ticket's SLA columns are computed; the ticket service calls it
on creation and on priority or category changes, the AI triage job when it auto-applies a
category. ``SlaPolicyService`` is the admins' policy management (audit-logged, never deleted).
"""

import uuid
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.core.ids import uuid7
from app.core.tenancy import TenantContext
from app.modules.audit.recorder import record_audit
from app.modules.sla.models import SlaPolicy
from app.modules.sla.repository import SlaPolicyRepository
from app.modules.sla.rules import due_times, match_policy
from app.modules.tickets.errors import FieldError
from app.modules.tickets.models import TicketCategory


async def sla_columns(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    priority: str,
    category_id: uuid.UUID | None,
    created_at: datetime,
) -> dict[str, Any]:
    """``sla_policy_id`` and both due times for these values (all None without a policy)."""
    policies = (
        await session.scalars(
            select(SlaPolicy).where(
                SlaPolicy.organization_id == organization_id, SlaPolicy.is_active.is_(True)
            )
        )
    ).all()
    policy = match_policy(policies, priority, category_id)
    if policy is None:
        return {"sla_policy_id": None, "first_response_due_at": None, "resolution_due_at": None}
    first, resolution = due_times(policy, created_at)
    return {
        "sla_policy_id": policy.id,
        "first_response_due_at": first,
        "resolution_due_at": resolution,
    }


_DUPLICATE = "An active policy already covers this priority and category."


class SlaPolicyService:
    def __init__(
        self,
        session: AsyncSession,
        context: TenantContext,
        *,
        clock: Callable[[], datetime],
        client_ip: str | None,
    ) -> None:
        self._session = session
        self._context = context
        self._clock = clock
        self._client_ip = client_ip
        self._policies = SlaPolicyRepository(session, context)

    async def list(self) -> Sequence[SlaPolicy]:
        return await self._policies.all()

    async def _check_category(self, category_id: uuid.UUID | None) -> None:
        if category_id is None:
            return
        found = await self._session.scalar(
            select(TicketCategory.id).where(
                TicketCategory.organization_id == self._context.organization_id,
                TicketCategory.id == category_id,
            )
        )
        if found is None:
            raise FieldError("category_id", "no such category")

    async def _flush(self) -> None:
        try:
            await self._session.flush()
        except IntegrityError as error:
            if "uq_sla_policies_active_target" in str(error.orig):
                raise ConflictError(_DUPLICATE) from None
            raise

    def _audit(self, policy: SlaPolicy, change: str) -> None:
        record_audit(
            self._session,
            organization_id=self._context.organization_id,
            actor_user_id=self._context.user_id,
            action="sla_policy_updated",
            entity_type="sla_policy",
            entity_id=policy.id,
            client_ip=self._client_ip,
            now=self._clock(),
            change=change,
            priority=policy.priority,
            first_response_minutes=policy.first_response_minutes,
            resolution_minutes=policy.resolution_minutes,
            is_active=policy.is_active,
        )

    async def create(self, values: dict[str, Any]) -> SlaPolicy:
        await self._check_category(values.get("category_id"))
        policy = self._policies.add(SlaPolicy(id=uuid7(), **values))
        await self._flush()
        await self._session.refresh(policy)
        self._audit(policy, "created")
        return policy

    async def update(self, policy_id: uuid.UUID, changes: dict[str, Any]) -> SlaPolicy:
        policy = await self._policies.get(policy_id)
        if policy is None:
            raise NotFoundError()
        if "category_id" in changes:
            await self._check_category(changes["category_id"])
        first = changes.get("first_response_minutes", policy.first_response_minutes)
        resolution = changes.get("resolution_minutes", policy.resolution_minutes)
        if resolution <= first:
            raise FieldError("resolution_minutes", "must be longer than the first response time")
        for key, value in changes.items():
            setattr(policy, key, value)
        await self._flush()
        await self._session.refresh(policy)
        self._audit(policy, "updated")
        return policy
