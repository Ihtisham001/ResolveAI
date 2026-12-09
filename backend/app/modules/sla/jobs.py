"""SLA sweep (P9-T2; FR-8.2, FR-8.3): at-risk and breach alerts, once per target and due time.

``sla_attention_tickets`` (SECURITY DEFINER, migration 0014) returns only identifiers of tickets
with a target that reached 80 % of its time or its due time and has no matching event yet. For
each, ``record_alert`` binds that organisation, locks the ticket under RLS, re-checks the state
(the ticket may have been answered, re-prioritised or closed since), then records a
``sla_at_risk`` or ``sla_breached`` ticket event (actor ``system``) and notifies the assignee, or
every active admin when the ticket is unassigned. Events and notifications are written in the
same transaction, so an alert is never half recorded.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ids import uuid7
from app.core.logging import get_logger
from app.core.tenancy import bind_tenant
from app.modules.notifications.models import Notification
from app.modules.sla.rules import ticket_sla
from app.modules.tickets.models import Ticket, TicketEvent
from app.modules.users.models import Role, User

logger = get_logger(__name__)

SWEEP_LIMIT = 500
KINDS = ("at_risk", "breached")
TARGETS = ("first_response", "resolution")


def _now() -> datetime:
    return datetime.now(UTC)


async def _recipients(session: AsyncSession, ticket: Ticket) -> list[uuid.UUID]:
    active = (User.organization_id == ticket.organization_id, User.status == "active")
    if ticket.assignee_id is not None:
        assignee = await session.scalar(
            select(User.id).where(*active, User.id == ticket.assignee_id)
        )
        if assignee is not None:
            return [assignee]
    admins = await session.scalars(
        select(User.id).join(User.role).where(*active, Role.key == "admin").order_by(User.id)
    )
    return list(admins)


async def record_alert(
    sessionmaker: async_sessionmaker[AsyncSession],
    organization_id: uuid.UUID,
    ticket_id: uuid.UUID,
    *,
    kind: str,
    target: str,
    clock: Callable[[], datetime],
) -> bool:
    """Record one alert if it is still due. Returns whether it was recorded."""
    if kind not in KINDS or target not in TARGETS:
        raise ValueError(f"unknown SLA alert: {kind!r} {target!r}")
    async with sessionmaker() as session:
        bind_tenant(session, organization_id)
        async with session.begin():
            ticket = (
                await session.execute(
                    select(Ticket)
                    .where(Ticket.organization_id == organization_id, Ticket.id == ticket_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if ticket is None:
                return False
            now = clock()
            sla = ticket_sla(ticket, now=now)
            if sla is None or ticket.status == "closed":
                return False
            status = sla.first_response if target == "first_response" else sla.resolution
            if status.state != kind:
                return False
            due_at = status.due_at.isoformat()
            already = await session.scalar(
                select(
                    exists().where(
                        TicketEvent.organization_id == organization_id,
                        TicketEvent.ticket_id == ticket_id,
                        TicketEvent.event_type == f"sla_{kind}",
                        TicketEvent.metadata_["target"].astext == target,
                        TicketEvent.metadata_["due_at"].astext.cast(DateTime(timezone=True))
                        == status.due_at,
                    )
                )
            )
            if already:
                return False
            session.add(
                TicketEvent(
                    id=uuid7(),
                    organization_id=organization_id,
                    ticket_id=ticket_id,
                    actor_user_id=None,
                    actor_type="system",
                    event_type=f"sla_{kind}",
                    metadata_={"target": target, "due_at": due_at},
                    created_at=now,
                )
            )
            payload = {
                "ticket_id": str(ticket.id),
                "reference": ticket.reference,
                "target": target,
                "due_at": due_at,
            }
            for user_id in await _recipients(session, ticket):
                session.add(
                    Notification(
                        id=uuid7(),
                        organization_id=organization_id,
                        user_id=user_id,
                        type=f"sla_{kind}",
                        payload=dict(payload),
                    )
                )
    return True


async def sweep_sla(ctx: dict[str, Any]) -> int:
    """Record the SLA alerts that are due. Returns how many were recorded."""
    now = _now()
    # The SECURITY DEFINER lookup returns only identifiers; each alert binds its organisation
    # and reads the ticket under RLS. No organisation is bound here.
    async with ctx["db"].sessionmaker() as session, session.begin():
        rows = (
            await session.execute(
                text(
                    "SELECT organization_id, ticket_id, kind, target "
                    "FROM sla_attention_tickets(:now, :n)"
                ),
                {"now": now, "n": SWEEP_LIMIT},
            )
        ).all()
    recorded = 0
    for organization_id, ticket_id, kind, target in rows:
        try:
            recorded += await record_alert(
                ctx["db"].sessionmaker,
                organization_id,
                ticket_id,
                kind=kind,
                target=target,
                clock=_now,
            )
        except Exception:  # one bad ticket must not stop the others
            logger.exception("sla_alert_failed", ticket_id=str(ticket_id))
    if rows:
        logger.info("sla_sweep", found=len(rows), recorded=recorded)
    return recorded
