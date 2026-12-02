"""Organisation-scoped customer lookups (P3-T3)."""

import uuid
from collections.abc import Sequence

from app.core.repository import TenantRepository
from app.modules.customers.models import Customer


class CustomerRepository(TenantRepository[Customer]):
    model = Customer

    async def by_user_id(self, user_id: uuid.UUID) -> Customer | None:
        """The customer profile of a portal login (registration creates it, P2-T3)."""
        return await self._one_or_none(self._select().where(Customer.user_id == user_id))

    async def by_ids(self, ids: set[uuid.UUID]) -> Sequence[Customer]:
        if not ids:
            return []
        return await self._all(self._select().where(Customer.id.in_(ids)))
