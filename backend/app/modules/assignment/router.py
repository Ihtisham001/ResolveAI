"""Workload view, agent profiles and the auto-assignment switch (P9-T3; FR-8.4, FR-8.5)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.modules.assignment.schemas import (
    AgentProfileUpdate,
    AssignmentSettings,
    AssignmentSettingsUpdate,
    SkillOut,
    WorkloadRow,
)
from app.modules.assignment.service import AssignmentService, StaffLoad
from app.modules.auth.dependencies import Auth, ClientIp, CurrentContext, TenantDb, require

router = APIRouter(tags=["assignment"])


def get_service(
    db: TenantDb, context: CurrentContext, auth: Auth, ip: ClientIp
) -> AssignmentService:
    return AssignmentService(db, context, clock=auth.now, client_ip=ip)


Service = Annotated[AssignmentService, Depends(get_service)]


def _row(load: StaffLoad) -> WorkloadRow:
    c = load.candidate
    return WorkloadRow(
        user_id=load.user_id,
        full_name=load.full_name,
        role=load.role,
        has_profile=load.has_profile,
        is_available=c.available,
        max_open_tickets=c.capacity,
        open_tickets=c.open_tickets,
        at_risk=load.at_risk,
        breached=load.breached,
        skills=[
            SkillOut(category_id=category_id, proficiency=level)
            for category_id, level in sorted(load.skill_levels.items(), key=lambda s: str(s[0]))
        ],
    )


@router.get(
    "/workload",
    response_model=list[WorkloadRow],
    dependencies=[require("tickets.assign.any")],
    summary="Open tickets, SLA risk and capacity per active staff member",
)
async def workload(service: Service) -> list[WorkloadRow]:
    return [_row(load) for load in await service.workload()]


@router.put(
    "/agents/{user_id}/profile",
    response_model=WorkloadRow,
    dependencies=[require("users.manage")],
    summary="Set a staff member's capacity, availability and skills (audit-logged)",
)
async def update_profile(
    user_id: uuid.UUID, body: AgentProfileUpdate, service: Service
) -> WorkloadRow:
    load = await service.update_profile(
        user_id,
        max_open_tickets=body.max_open_tickets,
        is_available=body.is_available,
        skills=[(skill.category_id, skill.proficiency) for skill in body.skills],
    )
    return _row(load)


@router.get(
    "/assignment-settings",
    response_model=AssignmentSettings,
    dependencies=[require("settings.manage")],
    summary="Whether new tickets are assigned automatically",
)
async def get_settings(service: Service) -> AssignmentSettings:
    return AssignmentSettings(auto_assign_enabled=await service.auto_assign())


@router.patch(
    "/assignment-settings",
    response_model=AssignmentSettings,
    dependencies=[require("settings.manage")],
    summary="Turn auto-assignment on or off (off by default)",
)
async def update_settings(body: AssignmentSettingsUpdate, service: Service) -> AssignmentSettings:
    enabled = await service.set_auto_assign(body.auto_assign_enabled)
    return AssignmentSettings(auto_assign_enabled=enabled)
