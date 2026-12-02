"""Organisation-scoped queries for user management and invitations (P2-T5)."""

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Select, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager

from app.core.repository import TenantRepository
from app.core.tenancy import TenantContext
from app.modules.auth.models import Invitation
from app.modules.users.models import Permission, Role, User, role_permissions

# Roles an admin can invite or assign (FR-1.5). Customers register themselves (FR-1.2).
STAFF_ROLES = ("agent", "admin")


class UserRepository(TenantRepository[User]):
    model = User

    def _staff(self) -> Select[User]:
        return (
            self._select()
            .join(User.role)
            .options(contains_eager(User.role))
            .where(Role.key.in_(STAFF_ROLES))
        )

    async def staff_page(
        self, *, role: str | None, status: str | None, limit: int, after: uuid.UUID | None
    ) -> Sequence[User]:
        statement = self._staff()
        if role is not None:
            statement = statement.where(Role.key == role)
        if status is not None:
            statement = statement.where(User.status == status)
        if after is not None:
            statement = statement.where(User.id < after)
        return await self._all(statement.order_by(User.id.desc()).limit(limit + 1))

    async def staff_for_update(self, user_id: uuid.UUID) -> User | None:
        """A staff member, row-locked for a role or status change. Customers are not returned."""
        return await self._one_or_none(
            self._staff().where(User.id == user_id).with_for_update(of=User)
        )

    async def lock_active_admins(self) -> list[uuid.UUID]:
        """Lock every active admin row and return their ids.

        Two concurrent demotions/deactivations both take these locks, so the second waits and
        then sees the first one's result: the organisation can never be left without an admin.
        """
        statement = (
            self._select()
            .join(User.role)
            .where(Role.key == "admin", User.status == "active")
            .order_by(User.id)
            .with_for_update(of=User)
        )
        return [user.id for user in await self._all(statement)]

    async def active_staff_member(self, user_id: uuid.UUID) -> User | None:
        """An active agent or admin (a valid ticket assignee, P3-T3), or None."""
        return await self._one_or_none(
            self._staff().where(User.id == user_id, User.status == "active")
        )

    async def active_admin_ids(self) -> list[uuid.UUID]:
        """Active admins (recipients of escalation notifications, P3-T3)."""
        statement = (
            self._select()
            .join(User.role)
            .where(Role.key == "admin", User.status == "active")
            .order_by(User.id)
        )
        return [user.id for user in await self._all(statement)]

    async def names_by_id(self, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Full names of the organisation's users with these ids (authors, assignees)."""
        if not ids:
            return {}
        return {
            user.id: user.full_name
            for user in await self._all(self._select().where(User.id.in_(ids)))
        }

    async def email_exists(self, email: str) -> bool:
        return (await self._one_or_none(self._select().where(User.email == email))) is not None


class InvitationRepository(TenantRepository[Invitation]):
    model = Invitation

    async def page(self, *, limit: int, after: uuid.UUID | None) -> Sequence[Invitation]:
        statement = self._select()
        if after is not None:
            statement = statement.where(Invitation.id < after)
        return await self._all(statement.order_by(Invitation.id.desc()).limit(limit + 1))

    async def get_for_update(self, invitation_id: uuid.UUID) -> Invitation | None:
        return await self._one_or_none(
            self._select().where(Invitation.id == invitation_id).with_for_update()
        )

    async def delete_pending_for_email(self, email: str) -> int:
        """Remove earlier unaccepted invitations for ``email`` (a new invitation replaces them)."""
        result = await self._session.execute(
            delete(Invitation)
            .where(
                Invitation.organization_id == self.context.organization_id,
                Invitation.email == email,
                Invitation.accepted_at.is_(None),
            )
            .returning(Invitation.id)
        )
        return len(result.scalars().all())

    async def remove(self, invitation: Invitation) -> None:
        if invitation.organization_id != self.context.organization_id:
            raise ValueError("the invitation belongs to a different organisation")
        await self._session.delete(invitation)


class RoleCatalog:
    """Read-only view of the roles visible to one organisation (system roles plus its own).

    ``roles`` is not a tenant-owned table (system roles have no organisation), so it does not use
    ``TenantRepository``; the explicit filter below mirrors its RLS policy.
    """

    def __init__(self, session: AsyncSession, context: TenantContext) -> None:
        self._session = session
        self._organization_id = context.organization_id

    def _visible(self) -> Select[Role]:
        return select(Role).where(
            or_(Role.organization_id.is_(None), Role.organization_id == self._organization_id)
        )

    async def by_key(self, key: str) -> Role | None:
        result = await self._session.execute(self._visible().where(Role.key == key))
        return result.scalar_one_or_none()

    async def keys_by_id(self) -> dict[uuid.UUID, str]:
        result = await self._session.execute(self._visible())
        return {role.id: role.key for role in result.scalars().all()}

    async def with_permissions(self) -> list[tuple[Role, list[str]]]:
        roles = list((await self._session.execute(self._visible().order_by(Role.key))).scalars())
        rows = await self._session.execute(
            select(role_permissions.c.role_id, Permission.key)
            .join(Permission, Permission.id == role_permissions.c.permission_id)
            .where(role_permissions.c.role_id.in_([role.id for role in roles]))
            .order_by(Permission.key)
        )
        keys: dict[uuid.UUID, list[str]] = {role.id: [] for role in roles}
        for role_id, key in rows:
            keys[role_id].append(key)
        return [(role, keys[role.id]) for role in roles]


def invitation_status(invitation: Invitation, now: datetime) -> str:
    if invitation.accepted_at is not None:
        return "accepted"
    if invitation.expires_at <= now:
        return "expired"
    return "pending"
