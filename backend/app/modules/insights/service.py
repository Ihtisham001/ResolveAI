"""Insights for admins (P10-T3; FR-9.4, FR-9.6): list, detail, status and an on-demand run.

An on-demand run does what the nightly job does for the caller's organisation, in the request's
session (bound to it). It is limited to one run per ``RUN_COOLDOWN`` per organisation, recorded
in ``organizations.settings`` under a row lock, so concurrent requests cannot both run.
"""

import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.tenancy import TenantContext
from app.modules.audit.recorder import record_audit
from app.modules.auth.errors import RateLimitedError
from app.modules.insights.models import BusinessInsight
from app.modules.insights.pipeline import RunSummary, run_in_session
from app.modules.organizations.models import Organization
from app.modules.tickets.models import TicketCategory

RUN_COOLDOWN: Final = timedelta(minutes=10)
LAST_RUN_SETTING: Final = "insights_last_run_at"
LIST_LIMIT: Final = 200


class InsightService:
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
        self._org = context.organization_id
        self._clock = clock
        self._client_ip = client_ip

    async def category_names(self) -> dict[uuid.UUID, str]:
        rows = await self._session.execute(
            select(TicketCategory.id, TicketCategory.name).where(
                TicketCategory.organization_id == self._org
            )
        )
        return dict(rows.tuples().all())

    async def list(self, status: str | None) -> list[BusinessInsight]:
        query = select(BusinessInsight).where(BusinessInsight.organization_id == self._org)
        if status is not None:
            query = query.where(BusinessInsight.status == status)
        query = query.order_by(
            BusinessInsight.current_end.desc(),
            BusinessInsight.score.desc(),
            BusinessInsight.id,
        ).limit(LIST_LIMIT)
        return list(await self._session.scalars(query))

    async def get(self, insight_id: uuid.UUID) -> BusinessInsight:
        insight = await self._session.scalar(
            select(BusinessInsight).where(
                BusinessInsight.organization_id == self._org, BusinessInsight.id == insight_id
            )
        )
        if insight is None:
            raise NotFoundError()
        return insight

    async def set_status(self, insight_id: uuid.UUID, status: str) -> BusinessInsight:
        insight = await self.get(insight_id)
        if insight.status != status:
            previous = insight.status
            insight.status = status
            await self._session.flush()
            await self._session.refresh(insight)
            record_audit(
                self._session,
                organization_id=self._org,
                actor_user_id=self._context.user_id,
                action="insight_status_changed",
                entity_type="business_insight",
                entity_id=insight.id,
                client_ip=self._client_ip,
                now=self._clock(),
                previous=previous,
                status=status,
            )
        return insight

    async def run(self) -> RunSummary:
        now = self._clock()
        settings = dict(
            (
                await self._session.execute(
                    select(Organization.settings)
                    .where(Organization.id == self._org)
                    .with_for_update()
                )
            ).scalar_one()
        )
        last = settings.get(LAST_RUN_SETTING)
        if isinstance(last, str):
            wait = datetime.fromisoformat(last) + RUN_COOLDOWN - now
            if wait > timedelta(0):
                raise RateLimitedError(int(wait.total_seconds()) + 1)
        settings[LAST_RUN_SETTING] = now.isoformat()
        await self._session.execute(
            update(Organization).where(Organization.id == self._org).values(settings=settings)
        )
        return await run_in_session(self._session, self._org, now)
