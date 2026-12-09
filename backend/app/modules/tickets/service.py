"""Ticket lifecycle service (P3-T3; FR-2.1 to FR-2.10, FR-2.13; US-C2 to US-C5, US-A6, US-A7).

Everything runs in the request's ``TenantDb`` session (one transaction, bound to the caller's
organisation, so RLS applies) through ``TenantRepository`` subclasses. A request's changes,
events and notifications commit together or not at all.

Rules enforced here (the router's ``require()`` has already checked the route's permission):

* **Scope.** Staff (``tickets.read.all``) see every ticket of their organisation. Customers see
  only tickets of their own customer profile: every customer query carries that filter, and
  another customer's ticket answers 404 exactly like a missing one (US-C3).
* **Internal notes** are never loaded for a customer (the query filters on visibility), and
  customers cannot write them. Staff need ``messages.internal`` to read or write them.
* **Concurrency.** Every change locks the ticket row first (``SELECT ... FOR UPDATE``). Staff
  changes name the version they were based on (``If-Match``, D-P3T3-3): a different version
  under the lock is ``409``. References come from the row-locked sequence.
* **Status** changes follow ``state_machine``. Every change writes a ``ticket_events`` row
  (FR-2.6). Assignment, customer replies and escalation notify the people concerned (FR-2.13).
* **Attachments** (P3-T5) belong to the message they came with: the ticket's first message on
  creation, a reply or an internal note. Anyone who may see that message may download them, and
  nobody else (a customer never gets an internal note's files). The router stores the files.
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.core.ids import uuid7
from app.core.tenancy import TenantContext
from app.modules.assignment.service import auto_assignee
from app.modules.auth.errors import PermissionDeniedError
from app.modules.customers.models import Customer
from app.modules.customers.repository import CustomerRepository
from app.modules.notifications.repository import NotificationRepository
from app.modules.organizations.models import Organization
from app.modules.sla.service import sla_columns
from app.modules.tickets import state_machine as sm
from app.modules.tickets.defaults import format_reference
from app.modules.tickets.errors import (
    FeedbackExistsError,
    FieldError,
    InvalidTransitionError,
    NoCustomerProfileError,
    StaleTicketError,
    TicketClosedError,
)
from app.modules.tickets.models import (
    Attachment,
    CustomerFeedback,
    Ticket,
    TicketCategory,
    TicketEvent,
    TicketMessage,
)
from app.modules.tickets.repository import (
    AttachmentRepository,
    CustomerFeedbackRepository,
    TicketCategoryRepository,
    TicketEventRepository,
    TicketFilters,
    TicketMessageRepository,
    TicketRepository,
    sort_value,
)
from app.modules.tickets.search import ListParams, encode_cursor
from app.modules.tickets.uploads import NewAttachment
from app.modules.users.repository import UserRepository

DEFAULT_REOPEN_WINDOW_DAYS = 7  # FR-2.10; organisation setting "reopen_window_days"
MAX_REOPEN_WINDOW_DAYS = 365


@dataclass(frozen=True)
class TicketPage:
    tickets: Sequence[Ticket]
    next_cursor: str | None


@dataclass(frozen=True)
class Names:
    """Labels for the ids a page of tickets, messages or events refers to."""

    categories: dict[uuid.UUID, TicketCategory]
    users: dict[uuid.UUID, str]
    customers: dict[uuid.UUID, Customer]


def _page[T](
    rows: Sequence[T], limit: int, key: Callable[[T], uuid.UUID]
) -> tuple[Sequence[T], str | None]:
    if len(rows) > limit:
        return rows[:limit], str(key(rows[limit - 1]))
    return rows, None


def reopen_window_days(settings: dict[str, Any]) -> int:
    """The organisation's reopen window; the default when unset or not a sane whole number."""
    value = settings.get("reopen_window_days")
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 0 <= value <= MAX_REOPEN_WINDOW_DAYS
    ):
        return value
    return DEFAULT_REOPEN_WINDOW_DAYS


def reopen_deadline(ticket: Ticket, window_days: int) -> datetime | None:
    if ticket.status != sm.RESOLVED or ticket.resolved_at is None:
        return None
    return ticket.resolved_at + timedelta(days=window_days)


class TicketService:
    def __init__(
        self,
        session: AsyncSession,
        context: TenantContext,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        self._session = session
        self._context = context
        self._clock = clock
        self._tickets = TicketRepository(session, context)
        self._messages = TicketMessageRepository(session, context)
        self._events = TicketEventRepository(session, context)
        self._attachments = AttachmentRepository(session, context)
        self._categories = TicketCategoryRepository(session, context)
        self._customers = CustomerRepository(session, context)
        self._users = UserRepository(session, context)
        self._notifications = NotificationRepository(session, context)
        self._feedback = CustomerFeedbackRepository(session, context)

    @property
    def now(self) -> datetime:
        return self._clock()

    # ------------------------------------------------------------------------ helpers

    async def own_customer(self) -> Customer:
        """The caller's customer profile (customer routes only)."""
        customer = await self._customers.by_user_id(self._context.user_id)
        if customer is None:
            raise NoCustomerProfileError()
        return customer

    async def reopen_window_days(self) -> int:
        settings = (
            await self._session.execute(
                select(Organization.settings).where(
                    Organization.id == self._context.organization_id
                )
            )
        ).scalar_one()
        return reopen_window_days(settings)

    def _record(
        self,
        ticket_id: uuid.UUID,
        event_type: str,
        *,
        from_value: dict[str, Any] | None = None,
        to_value: dict[str, Any] | None = None,
        **metadata: Any,
    ) -> None:
        self._events.add(
            TicketEvent(
                id=uuid7(),
                ticket_id=ticket_id,
                actor_user_id=self._context.user_id,
                actor_type="user",
                event_type=event_type,
                from_value=from_value,
                to_value=to_value,
                metadata_=metadata,
                created_at=self.now,
            )
        )

    def _notify(self, user_ids: Sequence[uuid.UUID], kind: str, ticket: Ticket) -> None:
        recipients = [user_id for user_id in user_ids if user_id != self._context.user_id]
        if recipients:
            self._notifications.notify(
                recipients,
                kind,
                {
                    "ticket_id": str(ticket.id),
                    "reference": ticket.reference,
                    "actor_user_id": str(self._context.user_id),
                },
            )

    async def _active_category(self, category_id: uuid.UUID) -> TicketCategory:
        category = await self._categories.get(category_id)
        if category is None or not category.is_active:
            raise FieldError("category_id", "Unknown or inactive category.")
        return category

    async def _sla(
        self, *, priority: str, category_id: uuid.UUID | None, created_at: datetime
    ) -> dict[str, Any]:
        """The SLA columns for these values (P9-T1): due times count from the creation."""
        return await sla_columns(
            self._session,
            self._context.organization_id,
            priority=priority,
            category_id=category_id,
            created_at=created_at,
        )

    async def _locked(self, ticket_id: uuid.UUID, *, customer_id: uuid.UUID | None) -> Ticket:
        ticket = await self._tickets.find_for_update(ticket_id, customer_id=customer_id)
        if ticket is None:
            raise NotFoundError()
        return ticket

    async def _locked_at_version(self, ticket_id: uuid.UUID, expected_version: int) -> Ticket:
        """A staff change: the ticket, locked, and still at the version the caller saw."""
        ticket = await self._locked(ticket_id, customer_id=None)
        if ticket.version != expected_version:
            raise StaleTicketError()
        if ticket.status == sm.CLOSED:
            raise TicketClosedError()
        return ticket

    def _status_changes(self, ticket: Ticket, target: str) -> dict[str, Any]:
        """Column changes for a move to ``target``, keeping the denormalised times consistent."""
        now = self.now
        changes: dict[str, Any] = {"status": target}
        if target == sm.RESOLVED:
            changes["resolved_at"] = now
            if ticket.first_resolved_at is None:
                changes["first_resolved_at"] = now
        elif target == sm.CLOSED:
            changes["closed_at"] = now
        elif target == sm.ESCALATED:
            changes["escalated"] = True
        if ticket.status == sm.RESOLVED and target == sm.OPEN:
            changes["resolved_at"] = None
            changes["reopen_count"] = ticket.reopen_count + 1
        return changes

    def _add_message(
        self, ticket: Ticket, *, body: str, author_type: str, visibility: str
    ) -> TicketMessage:
        return self._messages.add(
            TicketMessage(
                id=uuid7(),
                ticket_id=ticket.id,
                author_user_id=self._context.user_id,
                author_type=author_type,
                visibility=visibility,
                body=body,
                created_at=self.now,
            )
        )

    def _attach(self, message: TicketMessage, files: Sequence[NewAttachment]) -> None:
        for file in files:
            self._attachments.add(
                Attachment(
                    id=uuid7(),
                    ticket_id=message.ticket_id,
                    message_id=message.id,
                    storage_key=file.storage_key,
                    original_filename=file.filename,
                    content_type=file.content_type,
                    size_bytes=file.size,
                    sha256=file.sha256,
                    uploaded_by=self._context.user_id,
                    created_at=self.now,
                )
            )

    async def attachments_of(
        self, messages: Sequence[TicketMessage]
    ) -> dict[uuid.UUID, list[Attachment]]:
        """Attachments of messages the caller is already allowed to see, by message id."""
        found: dict[uuid.UUID, list[Attachment]] = {message.id: [] for message in messages}
        for attachment in await self._attachments.for_messages(list(found)):
            found[attachment.message_id].append(attachment)
        return found

    async def names(
        self,
        *,
        tickets: Sequence[Ticket] = (),
        user_ids: set[uuid.UUID] | None = None,
    ) -> Names:
        users = set(user_ids or set())
        users |= {ticket.assignee_id for ticket in tickets if ticket.assignee_id is not None}
        categories = await self._categories.by_ids(
            {ticket.category_id for ticket in tickets if ticket.category_id is not None}
        )
        customers = await self._customers.by_ids({ticket.customer_id for ticket in tickets})
        return Names(
            categories=categories,
            users=await self._users.names_by_id(users),
            customers={customer.id: customer for customer in customers},
        )

    # ---------------------------------------------------------------- customer actions

    async def create(
        self,
        *,
        subject: str,
        description: str,
        category_id: uuid.UUID | None,
        attachments: Sequence[NewAttachment] = (),
    ) -> Ticket:
        """FR-2.1/2.2: a portal ticket, its first public message and a ``created`` event."""
        customer = await self.own_customer()
        if category_id is not None:
            await self._active_category(category_id)
        prefix, number = await self._tickets.next_reference_number()
        now = self.now
        # The priority set below.
        sla = await self._sla(priority="medium", category_id=category_id, created_at=now)
        ticket = self._tickets.add(
            Ticket(
                id=uuid7(),
                reference=format_reference(prefix, number),
                customer_id=customer.id,
                subject=subject,
                description=description,
                status=sm.OPEN,
                priority="medium",
                priority_source="default",
                category_id=category_id,
                category_source="customer" if category_id is not None else None,
                source="portal",
                # The service clock, like the message and event below (P8-T0: the demo seed
                # replays history through this service with a simulated clock).
                created_at=now,
                **sla,
            )
        )
        await self._session.flush()
        # The description opens the conversation (SYSTEM_ARCHITECTURE.md §4.2, D-P3T3-5).
        first = self._add_message(
            ticket, body=description, author_type="customer", visibility="public"
        )
        await self._session.flush()  # the message row first: attachments refer to it
        self._attach(first, attachments)
        self._record(
            ticket.id,
            "created",
            to_value={
                "status": sm.OPEN,
                "priority": "medium",
                "category_id": str(category_id) if category_id else None,
            },
            source="portal",
        )
        await self._auto_assign(ticket)
        await self._session.flush()
        await self._session.refresh(ticket)
        return ticket

    async def _auto_assign(self, ticket: Ticket) -> None:
        """P9-T3 (FR-8.5): give a new ticket to the chosen agent when the organisation turned
        auto-assignment on. The event is the system's, and the notification names no actor."""
        assignee = await auto_assignee(
            self._session,
            self._context.organization_id,
            category_id=ticket.category_id,
            now=self.now,
        )
        if assignee is None:
            return
        await self._tickets.apply(ticket, {"assignee_id": assignee})
        self._events.add(
            TicketEvent(
                id=uuid7(),
                ticket_id=ticket.id,
                actor_user_id=None,
                actor_type="system",
                event_type="assigned",
                from_value={"assignee_id": None},
                to_value={"assignee_id": str(assignee)},
                metadata_={"auto": True},
                created_at=self.now,
            )
        )
        self._notifications.notify(
            [assignee],
            "ticket_assigned",
            {"ticket_id": str(ticket.id), "reference": ticket.reference},
        )

    async def _list(
        self, filters: TicketFilters, params: ListParams, *, customer_id: uuid.UUID | None
    ) -> TicketPage:
        rows = await self._tickets.page(
            filters,
            customer_id=customer_id,
            order=params.order,
            limit=params.limit,
            after=params.after,
        )
        if len(rows) <= params.limit:
            return TicketPage(rows, None)
        last = rows[params.limit - 1]
        cursor = encode_cursor(params.order, sort_value(last, params.order), last.id)
        return TicketPage(rows[: params.limit], cursor)

    async def customer_page(
        self, *, statuses: tuple[str, ...], reference: str | None, params: ListParams
    ) -> TicketPage:
        if params.order.field == "priority":  # internal; the customer route never offers it
            raise ValueError("customers cannot sort by priority")
        customer = await self.own_customer()
        stored = set(statuses)
        if sm.IN_PROGRESS in stored:  # customers see escalated tickets as in progress
            stored.add(sm.ESCALATED)
        filters = TicketFilters(
            statuses=tuple(sorted(stored)),
            reference=reference,
            q=params.q,
            created=params.created,
            updated=params.updated,
        )
        return await self._list(filters, params, customer_id=customer.id)

    async def customer_ticket(self, ticket_id: uuid.UUID) -> Ticket:
        customer = await self.own_customer()
        ticket = await self._tickets.find(ticket_id, customer_id=customer.id)
        if ticket is None:
            raise NotFoundError()
        return ticket

    async def customer_messages(
        self, ticket_id: uuid.UUID, *, limit: int, after: uuid.UUID | None
    ) -> tuple[Sequence[TicketMessage], str | None]:
        ticket = await self.customer_ticket(ticket_id)
        rows = await self._messages.page(ticket.id, public_only=True, limit=limit, after=after)
        return _page(rows, limit, lambda message: message.id)

    async def customer_reply(
        self, ticket_id: uuid.UUID, *, body: str, attachments: Sequence[NewAttachment] = ()
    ) -> TicketMessage:
        """US-C4: a reply to a Pending ticket moves it to In Progress and notifies the assignee."""
        customer = await self.own_customer()
        ticket = await self._locked(ticket_id, customer_id=customer.id)
        if not sm.customer_may_reply(ticket.status):
            if ticket.status == sm.RESOLVED:
                raise ConflictError("This ticket is resolved. Reopen it to continue.")
            raise TicketClosedError()
        message = self._add_message(ticket, body=body, author_type="customer", visibility="public")
        if attachments:
            await self._session.flush()
            self._attach(message, attachments)
        if ticket.status == sm.PENDING:
            ticket = await self._tickets.apply(ticket, self._status_changes(ticket, sm.IN_PROGRESS))
            self._record(
                ticket.id,
                "status_changed",
                from_value={"status": sm.PENDING},
                to_value={"status": sm.IN_PROGRESS},
                trigger="customer_reply",
            )
        if ticket.assignee_id is not None:
            self._notify([ticket.assignee_id], "customer_replied", ticket)
        await self._session.flush()
        return message

    async def reopen(self, ticket_id: uuid.UUID, *, message: str) -> Ticket:
        """US-C5: Resolved -> Open within the organisation's window, with a message."""
        customer = await self.own_customer()
        ticket = await self._locked(ticket_id, customer_id=customer.id)
        if not sm.customer_may_reopen(ticket.status):
            raise InvalidTransitionError(sm.customer_visible_status(ticket.status), sm.OPEN)
        deadline = reopen_deadline(ticket, await self.reopen_window_days())
        if deadline is None or self.now >= deadline:
            raise ConflictError("The reopen window for this ticket has passed.")
        self._add_message(ticket, body=message, author_type="customer", visibility="public")
        ticket = await self._tickets.apply(ticket, self._status_changes(ticket, sm.OPEN))
        self._record(
            ticket.id,
            "reopened",
            from_value={"status": sm.RESOLVED},
            to_value={"status": sm.OPEN},
            reopen_count=ticket.reopen_count,
        )
        if ticket.assignee_id is not None:
            self._notify([ticket.assignee_id], "customer_replied", ticket)
        await self._session.flush()
        return ticket

    async def customer_close(self, ticket_id: uuid.UUID) -> Ticket:
        """The customer confirms a resolution: Resolved -> Closed."""
        customer = await self.own_customer()
        ticket = await self._locked(ticket_id, customer_id=customer.id)
        if not sm.customer_may_close(ticket.status):
            raise InvalidTransitionError(sm.customer_visible_status(ticket.status), sm.CLOSED)
        ticket = await self._tickets.apply(ticket, self._status_changes(ticket, sm.CLOSED))
        self._record(
            ticket.id,
            "status_changed",
            from_value={"status": sm.RESOLVED},
            to_value={"status": sm.CLOSED},
            trigger="customer_confirmed",
        )
        await self._session.flush()
        return ticket

    async def feedback_of(self, ticket: Ticket) -> CustomerFeedback | None:
        """The rating of a ticket the caller may already see."""
        return await self._feedback.for_ticket(ticket.id)

    async def submit_feedback(
        self, ticket_id: uuid.UUID, *, rating: int, comment: str | None
    ) -> CustomerFeedback:
        """FR-2.11: one rating (1-5, optional comment) per resolved or closed ticket of the
        caller. Another customer's ticket is 404; a second rating, or a rating of a ticket that
        is not resolved or closed, is 409."""
        customer = await self.own_customer()
        ticket = await self._locked(ticket_id, customer_id=customer.id)
        if not sm.customer_may_rate(ticket.status):
            raise ConflictError("Only resolved or closed tickets can be rated.")
        if await self._feedback.for_ticket(ticket.id) is not None:
            raise FeedbackExistsError()
        feedback = self._feedback.add(
            CustomerFeedback(
                id=uuid7(),
                ticket_id=ticket.id,
                customer_id=customer.id,
                rating=rating,
                comment=comment,
                created_at=self.now,
            )
        )
        self._record(ticket.id, "feedback_submitted", to_value={"rating": rating})
        try:
            await self._session.flush()
        except IntegrityError:  # unreachable under the row lock; the unique ticket_id is final
            raise FeedbackExistsError() from None
        return feedback

    # ------------------------------------------------------------------- staff actions

    async def staff_page(self, filters: TicketFilters, params: ListParams) -> TicketPage:
        search = replace(filters, q=params.q, created=params.created, updated=params.updated)
        return await self._list(search, params, customer_id=None)

    async def staff_ticket(self, ticket_id: uuid.UUID) -> Ticket:
        ticket = await self._tickets.find(ticket_id, customer_id=None)
        if ticket is None:
            raise NotFoundError()
        return ticket

    async def update(
        self,
        ticket_id: uuid.UUID,
        expected_version: int,
        *,
        changes: dict[str, Any],
    ) -> Ticket:
        """Priority and/or category (``changes`` holds only the fields the caller sent)."""
        ticket = await self._locked_at_version(ticket_id, expected_version)
        values: dict[str, Any] = {}
        if "priority" in changes and changes["priority"] != ticket.priority:
            values |= {"priority": changes["priority"], "priority_source": "agent"}
            self._record(
                ticket.id,
                "priority_changed",
                from_value={"priority": ticket.priority, "source": ticket.priority_source},
                to_value={"priority": changes["priority"], "source": "agent"},
            )
        if "category_id" in changes and changes["category_id"] != ticket.category_id:
            new = changes["category_id"]
            if new is not None:
                await self._active_category(new)
            values |= {"category_id": new, "category_source": "agent" if new else None}
            self._record(
                ticket.id,
                "category_changed",
                from_value={
                    "category_id": str(ticket.category_id) if ticket.category_id else None,
                    "source": ticket.category_source,
                },
                to_value={"category_id": str(new) if new else None,
                          "source": "agent" if new else None},
            )  # fmt: skip
        if values:
            values |= await self._sla(
                priority=values.get("priority", ticket.priority),
                category_id=values.get("category_id", ticket.category_id),
                created_at=ticket.created_at,
            )
            ticket = await self._tickets.apply(ticket, values)
        await self._session.flush()
        return ticket

    async def apply_ai_category(
        self, ticket_id: uuid.UUID, expected_version: int, *, label: str | None,
        analysis_id: uuid.UUID,
    ) -> Ticket:  # fmt: skip
        """Accept an analysis's suggested category (P5-T8): ``category_source = 'ai'``.

        The event is the agent's (who accepted it) and names the analysis, so accepted and
        overridden suggestions can be counted. The label must map to exactly one active category.
        """
        ticket = await self._locked_at_version(ticket_id, expected_version)
        if label is None:
            raise FieldError("analysis_id", "this analysis has no suggested category")
        matches = await self._categories.active_by_ml_label(label)
        if len(matches) != 1:
            raise FieldError(
                "analysis_id", "no single active category has this analysis's suggested label"
            )
        category = matches[0]
        if ticket.category_id == category.id and ticket.category_source == "ai":
            return ticket
        self._record(
            ticket.id,
            "category_changed",
            from_value={
                "category_id": str(ticket.category_id) if ticket.category_id else None,
                "source": ticket.category_source,
            },
            to_value={"category_id": str(category.id), "source": "ai"},
            analysis_id=str(analysis_id),
            accepted_suggestion=True,
        )
        sla = await self._sla(
            priority=ticket.priority, category_id=category.id, created_at=ticket.created_at
        )
        ticket = await self._tickets.apply(ticket, {"category_id": category.id,
                                                    "category_source": "ai", **sla})  # fmt: skip
        await self._session.flush()
        return ticket

    async def apply_ai_priority(
        self, ticket_id: uuid.UUID, expected_version: int, *, level: str,
        metadata: dict[str, Any],
    ) -> Ticket:  # fmt: skip
        """Accept a recommended priority (P6-T4): ``priority_source = 'ai'``.

        The event is the agent's (who accepted it) and carries the score, reasons and rules
        version. The AI never changes a priority by itself (no auto-apply for priority).
        """
        ticket = await self._locked_at_version(ticket_id, expected_version)
        if ticket.priority == level and ticket.priority_source == "ai":
            return ticket
        self._record(
            ticket.id,
            "priority_changed",
            from_value={"priority": ticket.priority, "source": ticket.priority_source},
            to_value={"priority": level, "source": "ai"},
            accepted_suggestion=True,
            **metadata,
        )
        sla = await self._sla(
            priority=level, category_id=ticket.category_id, created_at=ticket.created_at
        )
        ticket = await self._tickets.apply(
            ticket, {"priority": level, "priority_source": "ai", **sla}
        )
        await self._session.flush()
        return ticket

    async def change_status(
        self, ticket_id: uuid.UUID, expected_version: int, *, target: str, reason: str | None
    ) -> Ticket:
        ticket = await self._locked_at_version(ticket_id, expected_version)
        if not sm.staff_may_set(ticket.status, target):
            raise InvalidTransitionError(ticket.status, target)
        previous = ticket.status
        ticket = await self._tickets.apply(ticket, self._status_changes(ticket, target))
        metadata = {"reason": reason} if reason else {}
        self._record(
            ticket.id,
            "status_changed",
            from_value={"status": previous},
            to_value={"status": target},
            **metadata,
        )
        await self._session.flush()
        return ticket

    async def escalate(self, ticket_id: uuid.UUID, expected_version: int, *, reason: str) -> Ticket:
        """FR-2.9: escalation needs a reason and notifies every active admin."""
        ticket = await self._locked_at_version(ticket_id, expected_version)
        if not sm.can_escalate(ticket.status):
            raise InvalidTransitionError(ticket.status, sm.ESCALATED)
        previous = ticket.status
        ticket = await self._tickets.apply(ticket, self._status_changes(ticket, sm.ESCALATED))
        self._record(
            ticket.id,
            "escalated",
            from_value={"status": previous},
            to_value={"status": sm.ESCALATED},
            reason=reason,
        )
        self._notify(await self._users.active_admin_ids(), "ticket_escalated", ticket)
        await self._session.flush()
        return ticket

    async def assign(
        self, ticket_id: uuid.UUID, expected_version: int, *, assignee: uuid.UUID | None
    ) -> Ticket:
        """FR-2.8. Without ``tickets.assign.any`` a caller may only take an unassigned ticket
        (or one already theirs) and release their own; anything else is 403."""
        ticket = await self._locked_at_version(ticket_id, expected_version)
        me = self._context.user_id
        may_assign_anyone = self._context.has("tickets.assign.any")
        if not may_assign_anyone and (
            assignee not in (None, me) or ticket.assignee_id not in (None, me)
        ):
            raise PermissionDeniedError()
        if assignee == ticket.assignee_id:
            return ticket
        if assignee is not None and await self._users.active_staff_member(assignee) is None:
            raise FieldError("assignee_id", "The assignee must be an active agent or admin.")
        previous = ticket.assignee_id
        ticket = await self._tickets.apply(ticket, {"assignee_id": assignee})
        self._record(
            ticket.id,
            "assigned",
            from_value={"assignee_id": str(previous) if previous else None},
            to_value={"assignee_id": str(assignee) if assignee else None},
        )
        if assignee is not None:
            self._notify([assignee], "ticket_assigned", ticket)
        await self._session.flush()
        return ticket

    async def staff_messages(
        self, ticket_id: uuid.UUID, *, limit: int, after: uuid.UUID | None
    ) -> tuple[Sequence[TicketMessage], str | None]:
        ticket = await self.staff_ticket(ticket_id)
        public_only = not self._context.has("messages.internal")
        rows = await self._messages.page(
            ticket.id, public_only=public_only, limit=limit, after=after
        )
        return _page(rows, limit, lambda message: message.id)

    async def staff_message(
        self,
        ticket_id: uuid.UUID,
        *,
        body: str,
        visibility: str,
        attachments: Sequence[NewAttachment] = (),
    ) -> TicketMessage:
        """A public reply or an internal note (US-A6). Notes need ``messages.internal``; a
        public reply needs an open conversation, and the first one sets ``first_response_at``."""
        if visibility == "internal" and not self._context.has("messages.internal"):
            raise PermissionDeniedError()
        ticket = await self._locked(ticket_id, customer_id=None)
        if visibility == "public":
            if not sm.staff_may_reply_publicly(ticket.status):
                raise TicketClosedError()
            if ticket.first_response_at is None:
                await self._tickets.apply(ticket, {"first_response_at": self.now})
        message = self._add_message(ticket, body=body, author_type="agent", visibility=visibility)
        if attachments:
            await self._session.flush()
            self._attach(message, attachments)
        await self._session.flush()
        return message

    # ---------------------------------------------------------------------- attachments

    async def customer_attachment(self, attachment_id: uuid.UUID) -> Attachment:
        """An attachment of a public message on one of the caller's own tickets, else 404."""
        customer = await self.own_customer()
        attachment = await self._attachments.visible(
            attachment_id, customer_id=customer.id, include_internal=False
        )
        if attachment is None:
            raise NotFoundError()
        return attachment

    async def staff_attachment(self, attachment_id: uuid.UUID) -> Attachment:
        """An attachment of the organisation; internal notes' files need ``messages.internal``
        (exactly like the notes themselves), else 404."""
        attachment = await self._attachments.visible(
            attachment_id,
            customer_id=None,
            include_internal=self._context.has("messages.internal"),
        )
        if attachment is None:
            raise NotFoundError()
        return attachment

    async def events(
        self, ticket_id: uuid.UUID, *, limit: int, after: uuid.UUID | None
    ) -> tuple[Sequence[TicketEvent], str | None]:
        ticket = await self.staff_ticket(ticket_id)
        rows = await self._events.page(ticket.id, limit=limit, after=after)
        return _page(rows, limit, lambda event: event.id)

    # ---------------------------------------------------------------------- categories

    async def categories(self, *, active_only: bool) -> Sequence[TicketCategory]:
        return await self._categories.all(active_only=active_only)

    async def create_category(self, *, key: str, name: str) -> TicketCategory:
        if await self._categories.key_exists(key):
            raise ConflictError("A category with this key already exists.")
        category = self._categories.add(TicketCategory(id=uuid7(), key=key, name=name))
        try:
            await self._session.flush()
        except IntegrityError:  # a concurrent request created the same key
            raise ConflictError("A category with this key already exists.") from None
        await self._session.refresh(category)
        return category

    async def update_category(
        self, category_id: uuid.UUID, *, name: str | None, is_active: bool | None
    ) -> TicketCategory:
        category = await self._categories.get_for_update(category_id)
        if category is None:
            raise NotFoundError()
        if name is not None:
            category.name = name
        if is_active is not None:
            category.is_active = is_active
        await self._session.flush()
        await self._session.refresh(category)
        return category
