"""SLA policy management (P9-T1, FR-8.1): admins with ``settings.manage``; staff can read them."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.modules.auth.dependencies import Auth, ClientIp, CurrentContext, TenantDb, require
from app.modules.sla.models import SlaPolicy
from app.modules.sla.schemas import SlaPolicyCreate, SlaPolicyOut, SlaPolicyUpdate
from app.modules.sla.service import SlaPolicyService

router = APIRouter(tags=["sla"])


def get_service(
    db: TenantDb, context: CurrentContext, auth: Auth, ip: ClientIp
) -> SlaPolicyService:
    return SlaPolicyService(db, context, clock=auth.now, client_ip=ip)


Service = Annotated[SlaPolicyService, Depends(get_service)]


def _out(policy: SlaPolicy) -> SlaPolicyOut:
    return SlaPolicyOut.model_validate(policy, from_attributes=True)


@router.get(
    "/sla-policies",
    response_model=list[SlaPolicyOut],
    dependencies=[require("tickets.read.all")],
    summary="All SLA policies, active first",
)
async def list_policies(service: Service) -> list[SlaPolicyOut]:
    return [_out(policy) for policy in await service.list()]


@router.post(
    "/sla-policies",
    status_code=status.HTTP_201_CREATED,
    response_model=SlaPolicyOut,
    dependencies=[require("settings.manage")],
    summary="Create an SLA policy (409 if an active one covers the same priority and category)",
)
async def create_policy(body: SlaPolicyCreate, service: Service) -> SlaPolicyOut:
    return _out(await service.create(body.model_dump()))


@router.patch(
    "/sla-policies/{policy_id}",
    response_model=SlaPolicyOut,
    dependencies=[require("settings.manage")],
    summary="Rename, retime, deactivate or reactivate a policy; existing due times keep",
)
async def update_policy(
    policy_id: uuid.UUID, body: SlaPolicyUpdate, service: Service
) -> SlaPolicyOut:
    return _out(await service.update(policy_id, body.model_dump(exclude_none=True)))
