"""Workload, agent profiles and auto-assignment (P9-T3; FR-8.4, FR-8.5).

``load_candidates`` reads every active staff member with their profile (or the defaults), skills,
open tickets and last assignment; ``rules.choose`` picks. ``auto_assignee`` is called by the
ticket service when a ticket is created and the organisation turned ``auto_assign_enabled`` on
(off by default). Choices of one organisation are serialised with a transaction-scoped advisory
lock, so two tickets created at once cannot both take someone's last free slot.
"""

import uuid
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, literal, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.tenancy import TenantContext
from app.modules.assignment.models import AgentProfile, AgentSkill
from app.modules.assignment.rules import (
    DEFAULT_CAPACITY,
    OPEN_STATUSES,
    Candidate,
    choose,
    default_available,
)
from app.modules.audit.recorder import record_audit
from app.modules.organizations.models import Organization
from app.modules.tickets.errors import FieldError
from app.modules.tickets.models import Ticket, TicketCategory, TicketEvent
from app.modules.users.models import Role, User
from app.modules.users.repository import STAFF_ROLES

AUTO_ASSIGN_SETTING = "auto_assign_enabled"


def auto_assign_enabled(settings: dict[str, Any]) -> bool:
    return settings.get(AUTO_ASSIGN_SETTING) is True


@dataclass(frozen=True)
class StaffLoad:
    """One row of the workload view."""

    user_id: uuid.UUID
    full_name: str
    role: str
    has_profile: bool
    candidate: Candidate
    at_risk: int
    breached: int
    skill_levels: dict[uuid.UUID, int]


async def _staff_loads(
    session: AsyncSession, organization_id: uuid.UUID, now: datetime
) -> list[StaffLoad]:
    org = organization_id
    staff = (
        await session.execute(
            select(User.id, User.full_name, Role.key, AgentProfile)
            .join(Role, Role.id == User.role_id)
            .outerjoin(
                AgentProfile,
                (AgentProfile.organization_id == org) & (AgentProfile.user_id == User.id),
            )
            .where(User.organization_id == org, User.status == "active", Role.key.in_(STAFF_ROLES))
            .order_by(User.full_name, User.id)
        )
    ).all()
    due = Ticket.sla_next_due_at
    allowed = func.extract("epoch", due - Ticket.created_at)
    used = func.extract("epoch", literal(now) - Ticket.created_at)
    counts = {
        row.assignee_id: row
        for row in (
            await session.execute(
                select(
                    Ticket.assignee_id,
                    func.count().label("open"),
                    func.count().filter(due <= now).label("breached"),
                    func.count().filter(due > now, used >= allowed * 0.8).label("at_risk"),
                )
                .where(
                    Ticket.organization_id == org,
                    Ticket.assignee_id.is_not(None),
                    Ticket.status.in_(OPEN_STATUSES),
                )
                .group_by(Ticket.assignee_id)
            )
        ).all()
    }
    skills: dict[uuid.UUID, dict[uuid.UUID, int]] = defaultdict(dict)
    for skill in await session.scalars(select(AgentSkill).where(AgentSkill.organization_id == org)):
        skills[skill.user_id][skill.category_id] = skill.proficiency
    # The last time each person was given a ticket (assignment events name the assignee).
    assignee = TicketEvent.to_value["assignee_id"].astext
    last = {
        uuid.UUID(row.assignee): row.at
        for row in (
            await session.execute(
                select(assignee.label("assignee"), func.max(TicketEvent.created_at).label("at"))
                .where(
                    TicketEvent.organization_id == org,
                    TicketEvent.event_type == "assigned",
                    assignee.is_not(None),
                )
                .group_by(assignee)
            )
        ).all()
    }
    loads = []
    for user_id, full_name, role, profile in staff:
        count = counts.get(user_id)
        loads.append(
            StaffLoad(
                user_id=user_id,
                full_name=full_name,
                role=role,
                has_profile=profile is not None,
                candidate=Candidate(
                    user_id=user_id,
                    available=profile.is_available if profile else default_available(role),
                    capacity=profile.max_open_tickets if profile else DEFAULT_CAPACITY,
                    open_tickets=count.open if count else 0,
                    skills=frozenset(skills[user_id]),
                    last_assigned_at=last.get(user_id),
                ),
                at_risk=count.at_risk if count else 0,
                breached=count.breached if count else 0,
                skill_levels=dict(skills[user_id]),
            )
        )
    return loads


async def auto_assignee(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    category_id: uuid.UUID | None,
    now: datetime,
) -> uuid.UUID | None:
    """Whom a new ticket goes to when auto-assignment is on, or None (it stays unassigned)."""
    settings = await session.scalar(
        select(Organization.settings).where(Organization.id == organization_id)
    )
    if not auto_assign_enabled(settings or {}):
        return None
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended('assign:' || :org, 0))"),
        {"org": str(organization_id)},
    )
    loads = await _staff_loads(session, organization_id, now)
    chosen = choose((load.candidate for load in loads), category_id)
    return chosen.user_id if chosen else None


class AssignmentService:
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

    async def workload(self) -> list[StaffLoad]:
        return await _staff_loads(self._session, self._org, self._clock())

    async def auto_assign(self) -> bool:
        settings = await self._session.scalar(
            select(Organization.settings).where(Organization.id == self._org)
        )
        return auto_assign_enabled(settings or {})

    async def set_auto_assign(self, enabled: bool) -> bool:
        stored = dict(
            (
                await self._session.execute(
                    select(Organization.settings)
                    .where(Organization.id == self._org)
                    .with_for_update()
                )
            ).scalar_one()
        )
        stored[AUTO_ASSIGN_SETTING] = enabled
        await self._session.execute(
            update(Organization).where(Organization.id == self._org).values(settings=stored)
        )
        return enabled

    async def update_profile(
        self,
        user_id: uuid.UUID,
        *,
        max_open_tickets: int,
        is_available: bool,
        skills: Sequence[tuple[uuid.UUID, int]],
    ) -> StaffLoad:
        """Replace one staff member's capacity, availability and skills (audit-logged)."""
        if not any(load.user_id == user_id for load in await self.workload()):
            raise NotFoundError()
        category_ids = {category_id for category_id, _ in skills}
        if len(category_ids) != len(skills):
            raise FieldError("skills", "each category may appear once")
        if category_ids:
            known = set(
                await self._session.scalars(
                    select(TicketCategory.id).where(
                        TicketCategory.organization_id == self._org,
                        TicketCategory.id.in_(category_ids),
                    )
                )
            )
            if known != category_ids:
                raise FieldError("skills", "no such category")
        profile = await self._session.scalar(
            select(AgentProfile).where(
                AgentProfile.organization_id == self._org, AgentProfile.user_id == user_id
            )
        )
        if profile is None:
            profile = AgentProfile(user_id=user_id, organization_id=self._org)
            self._session.add(profile)
        profile.max_open_tickets = max_open_tickets
        profile.is_available = is_available
        await self._session.execute(
            delete(AgentSkill).where(
                AgentSkill.organization_id == self._org, AgentSkill.user_id == user_id
            )
        )
        self._session.add_all(
            AgentSkill(
                user_id=user_id,
                category_id=category_id,
                organization_id=self._org,
                proficiency=proficiency,
            )
            for category_id, proficiency in skills
        )
        await self._session.flush()
        record_audit(
            self._session,
            organization_id=self._org,
            actor_user_id=self._context.user_id,
            action="agent_profile_updated",
            entity_type="user",
            entity_id=user_id,
            client_ip=self._client_ip,
            now=self._clock(),
            max_open_tickets=max_open_tickets,
            is_available=is_available,
            skills=len(skills),
        )
        return next(load for load in await self.workload() if load.user_id == user_id)
