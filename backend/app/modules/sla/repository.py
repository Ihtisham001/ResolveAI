"""SLA policy rows of the caller's organisation (P9-T1)."""

from collections.abc import Sequence

from sqlalchemy import case

from app.core.repository import TenantRepository
from app.modules.sla.models import SlaPolicy

# Most urgent first, as the inbox reads them (not alphabetical: critical, high, low, medium).
_PRIORITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


class SlaPolicyRepository(TenantRepository[SlaPolicy]):
    model = SlaPolicy

    async def active(self) -> Sequence[SlaPolicy]:
        return await self._all(self._select().where(SlaPolicy.is_active.is_(True)))

    async def all(self) -> Sequence[SlaPolicy]:
        statement = self._select().order_by(
            SlaPolicy.is_active.desc(),
            case(_PRIORITY_ORDER, value=SlaPolicy.priority, else_=len(_PRIORITY_ORDER)),
            SlaPolicy.name,
            SlaPolicy.id,
        )
        return await self._all(statement)
