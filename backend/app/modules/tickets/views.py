"""ORM rows -> response models (P3-T3). Customer views are built only from customer models,
which have no internal fields."""

import uuid
from datetime import datetime

from app.modules.tickets import state_machine as sm
from app.modules.tickets.models import Ticket, TicketCategory, TicketEvent, TicketMessage
from app.modules.tickets.schemas import (
    CategoryOut,
    CategoryRef,
    CustomerMessage,
    CustomerRef,
    CustomerTicket,
    CustomerTicketSummary,
    StaffMessage,
    StaffTicket,
    StaffTicketSummary,
    TicketEventOut,
    UserRef,
)
from app.modules.tickets.service import Names, reopen_deadline


def category_ref(category: TicketCategory | None) -> CategoryRef | None:
    if category is None:
        return None
    return CategoryRef(id=category.id, key=category.key, name=category.name)


def category_out(category: TicketCategory) -> CategoryOut:
    return CategoryOut(
        id=category.id, key=category.key, name=category.name, is_active=category.is_active
    )


def _user_ref(names: Names, user_id: uuid.UUID | None) -> UserRef | None:
    if user_id is None or user_id not in names.users:
        return None
    return UserRef(id=user_id, full_name=names.users[user_id])


def _category(names: Names, ticket: Ticket) -> CategoryRef | None:
    if ticket.category_id is None:
        return None
    return category_ref(names.categories.get(ticket.category_id))


def staff_summary(ticket: Ticket, names: Names) -> StaffTicketSummary:
    customer = names.customers[ticket.customer_id]
    return StaffTicketSummary(
        id=ticket.id,
        reference=ticket.reference,
        subject=ticket.subject,
        status=ticket.status,
        priority=ticket.priority,
        category=_category(names, ticket),
        assignee=_user_ref(names, ticket.assignee_id),
        customer=CustomerRef(id=customer.id, full_name=customer.full_name, email=customer.email),
        escalated=ticket.escalated,
        version=ticket.version,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
    )


def staff_ticket(ticket: Ticket, names: Names) -> StaffTicket:
    return StaffTicket(
        **staff_summary(ticket, names).model_dump(),
        description=ticket.description,
        priority_source=ticket.priority_source,
        category_source=ticket.category_source,
        source=ticket.source,
        reopen_count=ticket.reopen_count,
        first_response_at=ticket.first_response_at,
        first_resolved_at=ticket.first_resolved_at,
        resolved_at=ticket.resolved_at,
        closed_at=ticket.closed_at,
    )


def customer_summary(ticket: Ticket, names: Names) -> CustomerTicketSummary:
    return CustomerTicketSummary(
        id=ticket.id,
        reference=ticket.reference,
        subject=ticket.subject,
        status=sm.customer_visible_status(ticket.status),
        category=_category(names, ticket),
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
    )


def customer_ticket(
    ticket: Ticket, names: Names, *, window_days: int, now: datetime
) -> CustomerTicket:
    deadline = reopen_deadline(ticket, window_days)
    can_reopen = deadline is not None and now < deadline
    return CustomerTicket(
        **customer_summary(ticket, names).model_dump(),
        description=ticket.description,
        resolved_at=ticket.resolved_at,
        closed_at=ticket.closed_at,
        can_reopen=can_reopen,
        reopen_until=deadline if can_reopen else None,
    )


def staff_message(message: TicketMessage, names: Names) -> StaffMessage:
    return StaffMessage(
        id=message.id,
        ticket_id=message.ticket_id,
        author_type=message.author_type,
        author=_user_ref(names, message.author_user_id),
        visibility=message.visibility,
        body=message.body,
        created_at=message.created_at,
    )


def customer_message(message: TicketMessage, names: Names) -> CustomerMessage:
    if message.visibility != "public":  # the query never loads them; this is a second guard
        raise ValueError("internal messages are never shown to customers")
    return CustomerMessage(
        id=message.id,
        ticket_id=message.ticket_id,
        author_type=message.author_type,
        author_name=names.users.get(message.author_user_id) if message.author_user_id else None,
        body=message.body,
        created_at=message.created_at,
    )


def event_out(event: TicketEvent, names: Names) -> TicketEventOut:
    return TicketEventOut(
        id=event.id,
        ticket_id=event.ticket_id,
        event_type=event.event_type,
        actor_type=event.actor_type,
        actor=_user_ref(names, event.actor_user_id),
        from_value=event.from_value,
        to_value=event.to_value,
        metadata=event.metadata_,
        created_at=event.created_at,
    )
