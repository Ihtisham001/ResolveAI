"""Organisation-scoped queries for tickets, their conversation, history and categories (P3-T3).

Every repository starts from ``TenantRepository._select()`` (filtered on the context's
organisation; RLS applies as well). Customer scoping (own tickets only) is an extra filter the
service passes in; repositories never decide permissions.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    cast,
    func,
    literal,
    or_,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import REGCONFIG

from app.core.repository import TenantRepository
from app.modules.sla.rules import AT_RISK_SHARE
from app.modules.tickets.models import (
    SATISFIED_RATING,
    Attachment,
    CustomerFeedback,
    Ticket,
    TicketCategory,
    TicketEvent,
    TicketMessage,
    TicketSequence,
)
from app.modules.tickets.search import (
    FINISHED_STATUSES,
    MIN_FUZZY_CHARS,
    NO_SLA_DUE,
    NO_SLA_DUE_ACTIVE,
    PRIORITY_RANK,
    DateRange,
    Keyset,
    SortOrder,
)

REFERENCE_PATTERN = re.compile(r"^[A-Za-z0-9]{1,10}-[0-9]{6,}$")
SEARCH_CONFIG = "english"  # the configuration of the stored search_vector (migration 0003)


@dataclass(frozen=True)
class TicketFilters:
    """List filters: exact matches (P3-T3) plus text search and date ranges (P3-T4)."""

    statuses: tuple[str, ...] = ()
    priorities: tuple[str, ...] = ()
    category_id: uuid.UUID | None = None
    assignee_id: uuid.UUID | None = None
    unassigned: bool = False
    # P9-T2: "at_risk" (80 % of the next target's time used) or "breached" (next target overdue),
    # as of ``now``.
    sla: str | None = None
    now: datetime | None = None
    customer_id: uuid.UUID | None = None
    reference: str | None = None
    q: str | None = None
    created: DateRange = field(default_factory=DateRange)
    updated: DateRange = field(default_factory=DateRange)


def priority_rank() -> ColumnElement[int]:
    """low=0 ... critical=3, so that "-priority" lists the most urgent first."""
    return case(PRIORITY_RANK, value=Ticket.priority)


def sort_value(ticket: Ticket, order: SortOrder) -> datetime | int | None:
    """The value a cursor records for ``ticket`` in ``order`` (None: the id is the value)."""
    if order.field == "updated_at":
        return ticket.updated_at
    if order.field == "priority":
        return PRIORITY_RANK[ticket.priority]
    if order.field == "sla_due":
        if ticket.sla_next_due_at is not None:
            return ticket.sla_next_due_at
        return NO_SLA_DUE if ticket.status in FINISHED_STATUSES else NO_SLA_DUE_ACTIVE
    return None


def sla_due_key() -> ColumnElement[datetime]:
    no_due = case(
        (Ticket.status.in_(FINISHED_STATUSES), literal(NO_SLA_DUE)),
        else_=literal(NO_SLA_DUE_ACTIVE),
    )
    return func.coalesce(Ticket.sla_next_due_at, no_due)


def _search(q: str) -> ColumnElement[bool]:
    """Subject/description full-text match, fuzzy subject match, or exact reference.

    Only ticket columns are searched, never messages (D-P3T4-1). ``q`` is a bound parameter in
    every branch; ``websearch_to_tsquery`` accepts any input without raising.
    """
    query = func.websearch_to_tsquery(cast(SEARCH_CONFIG, REGCONFIG), q)
    matches: list[ColumnElement[bool]] = [Ticket.search_vector.op("@@")(query)]
    if len(q) >= MIN_FUZZY_CHARS:
        # word_similarity(q, subject) >= pg_trgm.word_similarity_threshold (0.6). Under forced RLS
        # neither this nor @@ can use its GIN index (not LEAKPROOF): DATABASE_DESIGN.md §3.2.
        matches.append(literal(q).op("<%")(Ticket.subject))
    if REFERENCE_PATTERN.fullmatch(q):
        matches.append(Ticket.reference == q.upper())
    return or_(*matches)


def _in_range(column: Any, dates: DateRange) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if dates.start is not None:
        conditions.append(column >= dates.start)
    if dates.end is not None:
        conditions.append(column < dates.end)
    return conditions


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

    async def status_counts(self, customer_id: uuid.UUID) -> dict[str, int]:
        """How many of one customer's tickets are in each status (P4-T3b, FR-2.12)."""
        statement = (
            self._scoped(customer_id)
            .with_only_columns(Ticket.status, func.count())
            .group_by(Ticket.status)
        )
        rows = (await self._session.execute(statement)).all()
        return {status: count for status, count in rows}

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
        order: SortOrder,
        limit: int,
        after: Keyset | None,
    ) -> Sequence[Ticket]:
        """One page in ``order`` (ties broken by id); one extra row tells if there is more."""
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
        if filters.q is not None:
            statement = statement.where(_search(filters.q))
        if filters.sla is not None and filters.now is not None:
            due = Ticket.sla_next_due_at
            if filters.sla == "breached":
                statement = statement.where(due <= filters.now)
            else:  # at_risk: same 80 % rule as app.modules.sla.rules
                used = func.extract("epoch", literal(filters.now) - Ticket.created_at)
                allowed = func.extract("epoch", due - Ticket.created_at)
                statement = statement.where(due > filters.now, used >= allowed * AT_RISK_SHARE)
        statement = statement.where(
            *_in_range(Ticket.created_at, filters.created),
            *_in_range(Ticket.updated_at, filters.updated),
        )
        return await self._all(self._ordered(statement, order, after).limit(limit + 1))

    @staticmethod
    def _ordered(
        statement: Select[Ticket], order: SortOrder, after: Keyset | None
    ) -> Select[Ticket]:
        """``ORDER BY key, id`` in one direction, continuing after ``after`` (row comparison)."""
        key: Any  # a column, the priority CASE expression, or None for the id order
        if order.field == "updated_at":
            key = Ticket.updated_at
        elif order.field == "priority":
            key = priority_rank()
        elif order.field == "sla_due":
            key = sla_due_key()
        else:  # created_at: the time-ordered UUIDv7 id
            key = None
        columns = [Ticket.id] if key is None else [key, Ticket.id]
        if after is not None:
            position = tuple_(*columns)
            bound = tuple_(*([after.id] if key is None else [after.value, after.id]))
            statement = statement.where(position < bound if order.descending else position > bound)
        direction = [column.desc() if order.descending else column.asc() for column in columns]
        return statement.order_by(*direction)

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


class AttachmentRepository(TenantRepository[Attachment]):
    """Attachment rows (P3-T5). Every attachment belongs to a message (D-P3T5-1), and a caller
    may see it exactly when they may see that message."""

    model = Attachment

    async def for_messages(self, message_ids: Sequence[uuid.UUID]) -> Sequence[Attachment]:
        """The attachments of messages the caller has already been allowed to see."""
        if not message_ids:
            return []
        statement = self._select().where(Attachment.message_id.in_(message_ids))
        return await self._all(statement.order_by(Attachment.created_at, Attachment.id))

    async def visible(
        self,
        attachment_id: uuid.UUID,
        *,
        customer_id: uuid.UUID | None,
        include_internal: bool,
    ) -> Attachment | None:
        """The attachment if its message is visible to the caller: public messages only unless
        ``include_internal``; only tickets of ``customer_id`` when given (customers)."""
        statement = (
            self._select()
            .join(
                TicketMessage,
                and_(
                    TicketMessage.organization_id == Attachment.organization_id,
                    TicketMessage.id == Attachment.message_id,
                    TicketMessage.ticket_id == Attachment.ticket_id,
                ),
            )
            .join(
                Ticket,
                and_(
                    Ticket.organization_id == Attachment.organization_id,
                    Ticket.id == Attachment.ticket_id,
                ),
            )
            .where(Attachment.id == attachment_id)
        )
        if not include_internal:
            statement = statement.where(TicketMessage.visibility == "public")
        if customer_id is not None:
            statement = statement.where(Ticket.customer_id == customer_id)
        return await self._one_or_none(statement)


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

    async def active_by_ml_label(self, label: str) -> Sequence[TicketCategory]:
        """Active categories carrying ``label`` (at most two: enough to tell if it is unique)."""
        return await self._all(
            self._select()
            .where(TicketCategory.ml_label == label, TicketCategory.is_active.is_(True))
            .order_by(TicketCategory.id)
            .limit(2)
        )

    async def key_exists(self, key: str) -> bool:
        return await self._one_or_none(self._select().where(TicketCategory.key == key)) is not None

    async def get_for_update(self, category_id: uuid.UUID) -> TicketCategory | None:
        return await self._one_or_none(
            self._select()
            .where(TicketCategory.id == category_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )


class CustomerFeedbackRepository(TenantRepository[CustomerFeedback]):
    model = CustomerFeedback

    async def for_ticket(self, ticket_id: uuid.UUID) -> CustomerFeedback | None:
        """A ticket's rating (the service has already checked who may see the ticket)."""
        return await self._one_or_none(
            self._select().where(CustomerFeedback.ticket_id == ticket_id)
        )

    async def summary(self, customer_id: uuid.UUID) -> tuple[int, int, float | None]:
        """One customer's ratings: how many, how many are 4 or 5, and the mean (P4-T3b)."""
        statement = (
            self._select()
            .where(CustomerFeedback.customer_id == customer_id)
            .with_only_columns(
                func.count(),
                func.count().filter(CustomerFeedback.rating >= SATISFIED_RATING),
                func.avg(CustomerFeedback.rating),
            )
        )
        total, satisfied, mean = (await self._session.execute(statement)).one()
        return int(total), int(satisfied), float(mean) if mean is not None else None

    async def recent(
        self, customer_id: uuid.UUID, *, limit: int
    ) -> Sequence[tuple[CustomerFeedback, uuid.UUID, str, str]]:
        """One customer's latest ratings with their ticket's id, reference and subject."""
        statement = (
            self._select()
            .join(
                Ticket,
                and_(
                    Ticket.organization_id == CustomerFeedback.organization_id,
                    Ticket.id == CustomerFeedback.ticket_id,
                ),
            )
            .where(CustomerFeedback.customer_id == customer_id)
            .add_columns(Ticket.id, Ticket.reference, Ticket.subject)
            .order_by(CustomerFeedback.created_at.desc(), CustomerFeedback.id.desc())
            .limit(limit)
        )
        return (await self._session.execute(statement)).all()
