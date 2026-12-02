"""Request/response bodies for user management, roles and invitations (API_DESIGN.md §2)."""

import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from app.modules.auth.schemas import Email, Name, Password

StaffRole = Literal["agent", "admin"]
UserStatus = Literal["active", "disabled"]
InvitationStatus = Literal["pending", "expired", "accepted"]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InvitationCreate(_Request):
    email: Email
    role: StaffRole


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    status: InvitationStatus
    invited_by: uuid.UUID
    created_at: datetime
    expires_at: datetime
    accepted_at: datetime | None


class InvitationCreated(InvitationOut):
    # Shown once, to the inviting admin only, so the link can be shared when email is disabled.
    accept_url: str
    email_sent: bool


class InvitationAccept(_Request):
    token: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    password: Password
    full_name: Name


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: str
    status: UserStatus
    last_login_at: datetime | None
    created_at: datetime


class UserUpdate(_Request):
    role: StaffRole | None = None
    status: UserStatus | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if self.role is None and self.status is None:
            raise ValueError("provide role and/or status")
        return self


class RoleOut(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    is_system: bool
    permissions: list[str]
