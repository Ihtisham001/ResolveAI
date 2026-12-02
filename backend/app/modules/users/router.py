"""User management, roles and invitations for admins (P2-T5; API_DESIGN.md §2 "Users & roles").

Every endpoint requires ``users.manage``. The organisation is the caller's (from the token);
users and invitations of other organisations answer 404. Customers are not managed here: they
register themselves, and ``/users`` lists and changes staff (agents and admins) only.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse

from app.core.mailer import DisabledMailer, Mailer
from app.core.pagination import Page, PageParams, page_params
from app.modules.auth.dependencies import (
    Auth,
    ClientIp,
    CurrentContext,
    SettingsDep,
    TenantDb,
    require,
)
from app.modules.auth.models import Invitation
from app.modules.users.models import User
from app.modules.users.schemas import (
    InvitationCreate,
    InvitationCreated,
    InvitationOut,
    RoleOut,
    StaffRole,
    UserOut,
    UserStatus,
    UserUpdate,
)
from app.modules.users.service import UserManagementService

router = APIRouter(tags=["users"], dependencies=[require("users.manage")])
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def get_mailer(request: Request) -> Mailer:
    mailer: Mailer | None = getattr(request.app.state, "mailer", None)
    return mailer if mailer is not None else DisabledMailer()


def get_service(
    db: TenantDb,
    context: CurrentContext,
    settings: SettingsDep,
    auth: Auth,
    mailer: Annotated[Mailer, Depends(get_mailer)],
    ip: ClientIp,
) -> UserManagementService:
    return UserManagementService(
        db, context, settings=settings, mailer=mailer, clock=auth.now, client_ip=ip
    )


Service = Annotated[UserManagementService, Depends(get_service)]
Paging = Annotated[PageParams, Depends(page_params)]


def _user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role.key,
        status="active" if user.status == "active" else "disabled",
        last_login_at=user.last_login_at,
        created_at=user.created_at,
    )


def _invitation_out(invitation: Invitation, role: str, invitation_status: str) -> InvitationOut:
    return InvitationOut.model_validate(
        {
            "id": invitation.id,
            "email": invitation.email,
            "role": role,
            "status": invitation_status,
            "invited_by": invitation.invited_by,
            "created_at": invitation.created_at,
            "expires_at": invitation.expires_at,
            "accepted_at": invitation.accepted_at,
        }
    )


# ------------------------------------------------------------------------------------ users


@router.get("/users", response_model=Page[UserOut], summary="List staff (agents and admins)")
async def list_users(
    service: Service,
    paging: Paging,
    role: Annotated[StaffRole | None, Query()] = None,
    user_status: Annotated[UserStatus | None, Query(alias="status")] = None,
) -> Page[UserOut]:
    users, next_cursor = await service.list_staff(
        role=role, status=user_status, limit=paging.limit, after=paging.after
    )
    return Page[UserOut](items=[_user_out(user) for user in users], next_cursor=next_cursor)


@router.patch(
    "/users/{user_id}",
    response_model=UserOut,
    summary="Change a staff member's role or status (FR-1.6)",
)
async def update_user(user_id: uuid.UUID, body: UserUpdate, service: Service) -> UserOut:
    user = await service.update_user(user_id, role=body.role, status=body.status)
    return _user_out(user)


@router.get("/roles", response_model=list[RoleOut], summary="Roles and their permissions")
async def list_roles(service: Service) -> list[RoleOut]:
    return [
        RoleOut(
            id=role.id,
            key=role.key,
            name=role.name,
            is_system=role.is_system,
            permissions=permissions,
        )
        for role, permissions in await service.list_roles()
    ]


# ------------------------------------------------------------------------------ invitations


@router.post(
    "/invitations",
    status_code=status.HTTP_201_CREATED,
    response_model=InvitationCreated,
    summary="Invite an agent or admin by email (FR-1.5)",
)
async def create_invitation(body: InvitationCreate, service: Service) -> JSONResponse:
    created = await service.invite(email=body.email, role=body.role)
    out = _invitation_out(created.invitation, created.role, "pending")
    body_out = InvitationCreated(
        **out.model_dump(), accept_url=created.accept_url, email_sent=created.email_sent
    )
    # The response carries a live single-use link: never cache it.
    return JSONResponse(
        body_out.model_dump(mode="json"), status_code=status.HTTP_201_CREATED, headers=NO_STORE
    )


@router.get("/invitations", response_model=Page[InvitationOut], summary="List invitations")
async def list_invitations(service: Service, paging: Paging) -> Page[InvitationOut]:
    items, next_cursor = await service.list_invitations(limit=paging.limit, after=paging.after)
    return Page[InvitationOut](
        items=[_invitation_out(*item) for item in items], next_cursor=next_cursor
    )


@router.delete(
    "/invitations/{invitation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke a pending invitation",
)
async def revoke_invitation(invitation_id: uuid.UUID, service: Service) -> Response:
    await service.revoke_invitation(invitation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
