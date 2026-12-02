"""User management and invitations for admins (P2-T5; FR-1.5, FR-1.6, US-M1).

All of it runs in the request's ``TenantDb`` session, bound to the admin's organisation, through
``TenantRepository`` subclasses. Every change writes an audit event in the same transaction.

Rules:

* Invitations are for staff roles (agent, admin) only, single use, expire after
  ``invitation_ttl_seconds`` (72 h) and are bound to one email and one organisation. Only the
  SHA-256 of the token is stored. Inviting an email again replaces its pending invitation, so only
  the newest link works.
* The plaintext link exists only in the email and, once, in the creating admin's API response
  (approved 2026-12-02). It is never logged or stored.
* An admin cannot change their own role or status, and the organisation always keeps at least one
  active admin (checked under row locks, so concurrent changes cannot both pass).
* A role or status change bumps ``permissions_version``, so the user's access tokens stop working
  at once (P2-T3/T4 check ``pv`` per request). Deactivation also revokes every session in the
  same transaction.
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError
from app.core.ids import uuid7
from app.core.mailer import Mailer, OutgoingEmail
from app.core.tenancy import TenantContext
from app.modules.audit.recorder import record_audit
from app.modules.auth.models import Invitation
from app.modules.auth.service import AuthService
from app.modules.auth.tokens import new_opaque_token
from app.modules.organizations.models import Organization
from app.modules.users.errors import LastAdminError, SelfManagementError
from app.modules.users.models import Role, User
from app.modules.users.repository import (
    InvitationRepository,
    RoleCatalog,
    UserRepository,
    invitation_status,
)


@dataclass(frozen=True)
class CreatedInvitation:
    invitation: Invitation
    role: str
    accept_url: str
    email_sent: bool


def _one_line(value: str) -> str:
    return " ".join(value.split())


class UserManagementService:
    def __init__(
        self,
        session: AsyncSession,
        context: TenantContext,
        *,
        settings: Settings,
        mailer: Mailer,
        clock: Callable[[], datetime],
        client_ip: str | None,
    ) -> None:
        self._session = session
        self._context = context
        self._settings = settings
        self._mailer = mailer
        self._clock = clock
        self._client_ip = client_ip
        self._users = UserRepository(session, context)
        self._invitations = InvitationRepository(session, context)
        self._roles = RoleCatalog(session, context)

    def _audit(
        self, action: str, entity_type: str, entity_id: uuid.UUID, **details: object
    ) -> None:
        record_audit(
            self._session,
            organization_id=self._context.organization_id,
            actor_user_id=self._context.user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            client_ip=self._client_ip,
            now=self._clock(),
            **details,
        )

    async def _staff_role(self, key: str) -> Role:
        role = await self._roles.by_key(key)
        if role is None:  # the system roles are seeded by migration 0002
            raise RuntimeError(f"role {key!r} is missing")
        return role

    # ------------------------------------------------------------------------------ users

    async def list_staff(
        self, *, role: str | None, status: str | None, limit: int, after: uuid.UUID | None
    ) -> tuple[Sequence[User], str | None]:
        rows = await self._users.staff_page(role=role, status=status, limit=limit, after=after)
        if len(rows) > limit:
            return rows[:limit], str(rows[limit - 1].id)
        return rows, None

    async def update_user(
        self, user_id: uuid.UUID, *, role: str | None, status: str | None
    ) -> User:
        if user_id == self._context.user_id:
            raise SelfManagementError()
        # Lock order: all active admins (by id), then the target. Every change takes the same
        # order, so concurrent changes serialise instead of deadlocking.
        active_admins = await self._users.lock_active_admins()
        user = await self._users.staff_for_update(user_id)
        if user is None:
            raise NotFoundError()
        old_role, old_status = user.role.key, user.status
        new_role, new_status = role or old_role, status or old_status
        if (new_role, new_status) == (old_role, old_status):
            return user

        loses_admin = (old_role, old_status) == ("admin", "active") and (
            (new_role, new_status) != ("admin", "active")
        )
        if loses_admin and not any(admin != user.id for admin in active_admins):
            raise LastAdminError()

        now = self._clock()
        if new_role != old_role:
            user.role = await self._staff_role(new_role)
            self._audit("role_changed", "user", user.id, old_role=old_role, new_role=new_role)
        if new_status != old_status:
            user.status = new_status
            if new_status == "disabled":
                revoked = await AuthService.revoke_user_sessions(self._session, user.id, now=now)
                self._audit("user_deactivated", "user", user.id, sessions_revoked=revoked)
            else:
                self._audit("user_reactivated", "user", user.id)
        user.permissions_version += 1  # invalidates outstanding access tokens immediately
        await self._session.flush()
        return user

    async def list_roles(self) -> list[tuple[Role, list[str]]]:
        return await self._roles.with_permissions()

    # ------------------------------------------------------------------------ invitations

    async def list_invitations(
        self, *, limit: int, after: uuid.UUID | None
    ) -> tuple[list[tuple[Invitation, str, str]], str | None]:
        rows = await self._invitations.page(limit=limit, after=after)
        next_cursor = str(rows[limit - 1].id) if len(rows) > limit else None
        role_keys = await self._roles.keys_by_id()
        now = self._clock()
        items = [
            (invitation, role_keys[invitation.role_id], invitation_status(invitation, now))
            for invitation in rows[:limit]
        ]
        return items, next_cursor

    async def invite(self, *, email: str, role: str) -> CreatedInvitation:
        if await self._users.email_exists(email):
            raise ConflictError("A user with this email already exists in this organisation.")
        staff_role = await self._staff_role(role)
        replaced = await self._invitations.delete_pending_for_email(email)
        token, token_hash = new_opaque_token()
        now = self._clock()
        invitation = self._invitations.add(
            Invitation(
                id=uuid7(),
                email=email,
                role_id=staff_role.id,
                token_hash=token_hash,
                invited_by=self._context.user_id,
                created_at=now,
                expires_at=now + timedelta(seconds=self._settings.invitation_ttl_seconds),
            )
        )
        self._audit("user_invited", "invitation", invitation.id, role=role, replaced=replaced)
        organization_name = (
            await self._session.execute(
                select(Organization.name).where(Organization.id == self._context.organization_id)
            )
        ).scalar_one()
        # Commit before sending: an email must never point at an invitation that was rolled back.
        await self._session.commit()

        accept_url = f"{self._settings.app_base_url}/invitations/accept#token={token}"
        sent = await self._mailer.send(
            OutgoingEmail(
                to=email,
                subject=f"You're invited to join {_one_line(organization_name)} on ResolveAI",
                text=(
                    f"You have been invited to join {_one_line(organization_name)} on ResolveAI "
                    f"as {staff_role.name}.\n\n"
                    f"Accept the invitation and choose your password:\n{accept_url}\n\n"
                    f"The link works once and expires on "
                    f"{invitation.expires_at:%Y-%m-%d %H:%M} UTC.\n"
                    "If you did not expect this email, you can ignore it.\n"
                ),
            )
        )
        return CreatedInvitation(invitation, role, accept_url, sent)

    async def revoke_invitation(self, invitation_id: uuid.UUID) -> None:
        invitation = await self._invitations.get_for_update(invitation_id)
        if invitation is None:
            raise NotFoundError()
        if invitation.accepted_at is not None:
            raise ConflictError("This invitation has already been accepted.")
        await self._invitations.remove(invitation)
        self._audit("invitation_revoked", "invitation", invitation.id)
