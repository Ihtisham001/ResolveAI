"""Organisation-scoped queries for tickets, their conversation, history and categories (P3-T3).

Every repository starts from ``TenantRepository._select()`` (filtered on the context's
organisation; RLS applies as well). Customer scoping (own tickets only) is an extra filter the
service passes in; repositories never decide permissions.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, update

from app.core.repository import TenantRepository
from app.modules.tickets.models import (
    Ticket,
    TicketCategory,
    TicketEvent,
    TicketMessage,
    TicketSequence,
)


@dataclass(frozen=True)
class TicketFilters:
    """Exact-match list filters (P3-T3, D-P3T3-4; search, date ranges and sorting are P3-T4)."""

    statuses: tuple[str, ...] = ()
    priorities: tuple[str, ...] = ()
    category_id: uuid.UUID | None = None
    assignee_id: uuid.UUID | None = None
    unassigned: bool = False
    customer_id: uuid.UUID | None = None
    reference: str | None = None


class TicketRepository(TenantRepository[Ticket]):
    model = Ticket

    def _scoped(self, customer_id: uuid.UUID | None) -> Select[Ticket]:
        """Tickets of the organisation; of one customer when ``customer_id`` is given."""
        statement = self._select()
        if customer_id is not None:
            statement = statement.where(Ticket.customer_id == customer_id)
        return statement

    async def find(self, ticket_id: uuid.UUID, *, customer_id: uuid.UUID | None) -> Ticket | None:
        return await self._one_or_none(self._scoped(customer_id).where(Ticket.id == ticket_id))

    async def find_for_update(
        self, ticket_id: uuid.UUID, *, customer_id: uuid.UUID | None
    ) -> Ticket | None:
        """The ticket, row-locked until the transaction ends.

        Every change to a ticket takes this lock first, so concurrent changes are applied one at
        a time, and an ``If-Match`` version compared under the lock cannot go stale before the
        update. ``populate_existing`` replaces any copy already in the session.
        """
        statement = (
            self._scoped(customer_id)
            .where(Ticket.id == ticket_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return await self._one_or_none(statement)

    async def page(
        self,
        filters: TicketFilters,
        *,
        customer_id: uuid.UUID | None,
        limit: int,
        after: uuid.UUID | None,
    ) -> Sequence[Ticket]:
        """Newest first (UUIDv7 ids are time-ordered); one extra row tells if there is more."""
        statement = self._scoped(customer_id)
        if filters.statuses:
            statement = statement.where(Ticket.status.in_(filters.statuses))
        if filters.priorities:
            statement = statement.where(Ticket.priority.in_(filters.priorities))
        if filters.category_id is not None:
            statement = statement.where(Ticket.category_id == filters.category_id)
        if filters.unassigned:
            statement = statement.where(Ticket.assignee_id.is_(None))
        elif filters.assignee_id is not None:
            statement = statement.where(Ticket.assignee_id == filters.assignee_id)
        if filters.customer_id is not None:
            statement = statement.where(Ticket.customer_id == filters.customer_id)
        if filters.reference is not None:
            statement = statement.where(Ticket.reference == filters.reference)
        if after is not None:
            statement = statement.where(Ticket.id < after)
        return await self._all(statement.order_by(Ticket.id.desc()).limit(limit + 1))

    async def apply(self, ticket: Ticket, changes: dict[str, Any]) -> Ticket:
        """Write ``changes`` to a ticket locked by ``find_for_update``; returns the new state.

        The ``bump_ticket_version`` and ``set_updated_at`` triggers set ``version`` and
        ``updated_at``; ``RETURNING`` reads them back in the same statement.
        """
        statement = (
            update(Ticket)
            .where(
                Ticket.organization_id == self.context.organization_id,
                Ticket.id == ticket.id,
            )
            .values(**changes)
            .returning(Ticket)
            .execution_options(populate_existing=True, synchronize_session=False)
        )
        return (await self._session.execute(statement)).scalar_one()

    async def next_reference_number(self) -> tuple[str, int]:
        """Take the organisation's next ticket number: ``(prefix, number)``.

        ``UPDATE ... RETURNING`` row-locks the sequence until the creating transaction ends, so
        concurrent creations get distinct numbers, and a rolled-back creation gives its number
        back (DATABASE_DESIGN.md §3.2).
        """
        statement = (
            update(TicketSequence)
            .where(TicketSequence.organization_id == self.context.organization_id)
            .values(next_value=TicketSequence.next_value + 1)
            .returning(TicketSequence.prefix, TicketSequence.next_value - 1)
        )
        row = (await self._session.execute(statement)).one_or_none()
        if row is None:  # seeded at organisation creation (P3-T2) and backfilled by 0003
            raise RuntimeError("the organisation has no ticket sequence")
        return str(row[0]), int(row[1])


class TicketMessageRepository(TenantRepository[TicketMessage]):
    model = TicketMessage

    async def page(
        self,
        ticket_id: uuid.UUID,
        *,
        public_only: bool,
        limit: int,
        after: uuid.UUID | None,
    ) -> Sequence[TicketMessage]:
        """A conversation in the order it happened (oldest first; the cursor is the last id)."""
        statement = self._select().where(TicketMessage.ticket_id == ticket_id)
        if public_only:
            statement = statement.where(TicketMessage.visibility == "public")
        if after is not None:
            statement = statement.where(TicketMessage.id > after)
        return await self._all(statement.order_by(TicketMessage.id).limit(limit + 1))

    async def has_public_staff_reply(self, ticket_id: uuid.UUID) -> bool:
        statement = (
            self._select()
            .where(
                TicketMessage.ticket_id == ticket_id,
                TicketMessage.author_type == "agent",
                TicketMessage.visibility == "public",
            )
            .limit(1)
        )
        return await self._one_or_none(statement) is not None


class TicketEventRepository(TenantRepository[TicketEvent]):
    model = TicketEvent

    async def page(
        self, ticket_id: uuid.UUID, *, limit: int, after: uuid.UUID | None
    ) -> Sequence[TicketEvent]:
        """A ticket's history, oldest first (the cursor is the last id)."""
        statement = self._select().where(TicketEvent.ticket_id == ticket_id)
        if after is not None:
            statement = statement.where(TicketEvent.id > after)
        return await self._all(statement.order_by(TicketEvent.id).limit(limit + 1))


class TicketCategoryRepository(TenantRepository[TicketCategory]):
    model = TicketCategory

    async def all(self, *, active_only: bool) -> Sequence[TicketCategory]:
        statement = self._select()
        if active_only:
            statement = statement.where(TicketCategory.is_active.is_(True))
        return await self._all(statement.order_by(TicketCategory.name, TicketCategory.id))

    async def by_ids(self, ids: set[uuid.UUID]) -> dict[uuid.UUID, TicketCategory]:
        if not ids:
            return {}
        rows = await self._all(self._select().where(TicketCategory.id.in_(ids)))
        return {row.id: row for row in rows}

    async def key_exists(self, key: str) -> bool:
        return await self._one_or_none(self._select().where(TicketCategory.key == key)) is not None

    async def get_for_update(self, category_id: uuid.UUID) -> TicketCategory | None:
        return await self._one_or_none(
            self._select()
            .where(TicketCategory.id == category_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
