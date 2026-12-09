"""SLA policy rows of the caller's organisation (P9-T1)."""

from collections.abc import Sequence

from app.core.repository import TenantRepository
from app.modules.sla.models import SlaPolicy


class SlaPolicyRepository(TenantRepository[SlaPolicy]):
    model = SlaPolicy

    async def active(self) -> Sequence[SlaPolicy]:
        return await self._all(self._select().where(SlaPolicy.is_active.is_(True)))

    async def all(self) -> Sequence[SlaPolicy]:
        statement = self._select().order_by(
            SlaPolicy.is_active.desc(), SlaPolicy.priority, SlaPolicy.name, SlaPolicy.id
        )
        return await self._all(statement)
