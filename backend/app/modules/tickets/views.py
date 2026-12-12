"""ORM rows -> response models (P3-T3). Customer views are built only from customer models,
which have no internal fields."""

import uuid
from collections.abc import Sequence
from datetime import datetime

from app.modules.sla.rules import ticket_sla
from app.modules.tickets import state_machine as sm
from app.modules.tickets.models import (
    Attachment,
    CustomerFeedback,
    Ticket,
    TicketCategory,
    TicketEvent,
    TicketMessage,
)
from app.modules.tickets.schemas import (
    AttachmentOut,
    CategoryOut,
    CategoryRef,
    CustomerMessage,
    CustomerRef,
    CustomerTicket,
    CustomerTicketSummary,
    FeedbackOut,
    SlaTargetOut,
    StaffMessage,
    StaffTicket,
    StaffTicketSummary,
    TicketEventOut,
    TicketSlaOut,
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


def sla_out(ticket: Ticket, now: datetime) -> TicketSlaOut | None:
    sla = ticket_sla(ticket, now=now)
    if sla is None:
        return None
    return TicketSlaOut(
        first_response=SlaTargetOut(
            due_at=sla.first_response.due_at,
            state=sla.first_response.state,
            met_at=sla.first_response.met_at,
        ),
        resolution=SlaTargetOut(
            due_at=sla.resolution.due_at,
            state=sla.resolution.state,
            met_at=sla.resolution.met_at,
        ),
    )


def staff_summary(ticket: Ticket, names: Names, now: datetime) -> StaffTicketSummary:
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
        sla=sla_out(ticket, now),
    )


def staff_ticket(ticket: Ticket, names: Names, now: datetime) -> StaffTicket:
    return StaffTicket(
        **staff_summary(ticket, names, now).model_dump(),
        description=ticket.description,
        priority_source=ticket.priority_source,
        category_source=ticket.category_source,
        source=ticket.source,
        reopen_count=ticket.reopen_count,
        first_response_at=ticket.first_response_at,
        first_resolved_at=ticket.first_resolved_at,
        resolved_at=ticket.resolved_at,
        closed_at=ticket.closed_at,
        next_statuses=sm.staff_next_statuses(ticket.status),
        can_escalate=sm.can_escalate(ticket.status),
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


def feedback_out(feedback: CustomerFeedback) -> FeedbackOut:
    return FeedbackOut(
        rating=feedback.rating, comment=feedback.comment, created_at=feedback.created_at
    )


def customer_ticket(
    ticket: Ticket,
    names: Names,
    *,
    window_days: int,
    now: datetime,
    feedback: CustomerFeedback | None = None,
) -> CustomerTicket:
    deadline = reopen_deadline(ticket, window_days)
    can_reopen = deadline is not None and now < deadline
    if feedback is not None and feedback.ticket_id != ticket.id:
        raise ValueError("feedback of another ticket")
    return CustomerTicket(
        **customer_summary(ticket, names).model_dump(),
        description=ticket.description,
        resolved_at=ticket.resolved_at,
        closed_at=ticket.closed_at,
        can_reopen=can_reopen,
        reopen_until=deadline if can_reopen else None,
        can_rate=feedback is None and sm.customer_may_rate(ticket.status),
        feedback=feedback_out(feedback) if feedback is not None else None,
    )


def attachment_out(attachment: Attachment) -> AttachmentOut:
    return AttachmentOut(
        id=attachment.id,
        filename=attachment.original_filename,
        content_type=attachment.content_type,  # one of the four: a database check
        size_bytes=attachment.size_bytes,
        created_at=attachment.created_at,
    )


def _attachments_of(
    message: TicketMessage, attachments: Sequence[Attachment]
) -> list[AttachmentOut]:
    if any(attachment.message_id != message.id for attachment in attachments):
        raise ValueError("an attachment of another message")
    return [attachment_out(attachment) for attachment in attachments]


def staff_message(
    message: TicketMessage, names: Names, attachments: Sequence[Attachment] = ()
) -> StaffMessage:
    return StaffMessage(
        id=message.id,
        ticket_id=message.ticket_id,
        author_type=message.author_type,
        author=_user_ref(names, message.author_user_id),
        visibility=message.visibility,
        body=message.body,
        attachments=_attachments_of(message, attachments),
        created_at=message.created_at,
    )


def customer_message(
    message: TicketMessage, names: Names, attachments: Sequence[Attachment] = ()
) -> CustomerMessage:
    if message.visibility != "public":  # the query never loads them; this is a second guard
        raise ValueError("internal messages are never shown to customers")
    return CustomerMessage(
        id=message.id,
        ticket_id=message.ticket_id,
        author_type=message.author_type,
        author_name=names.users.get(message.author_user_id) if message.author_user_id else None,
        body=message.body,
        attachments=_attachments_of(message, attachments),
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
