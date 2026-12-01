"""Authentication core (P2-T2): login, refresh-token rotation, logout, session revocation.

No HTTP here; the endpoints (P2-T3) call these methods.

Organisation context is always established server-side:

1. **Resolve** the organisation with a P2-T1 resolver function in a session with *no* tenant bound
   (``auth_resolve_organization(slug)`` for login, ``auth_resolve_session_organization(hash)``
   for refresh/logout). They return only an organisation id.
2. **Bind** that id with ``bind_tenant()`` on a *new* session and do everything else under RLS.

Refresh rotation (SECURITY_DESIGN.md §2): every refresh revokes the presented session row and
inserts a new one in the same ``family_id``. The row is locked (``SELECT ... FOR UPDATE``), so
concurrent refreshes of the same token are serialised: exactly one rotates. Presenting a token
whose row is revoked **and has a newer row in its family** is reuse of a rotated token. The whole
family is then revoked and the event audited. (A token revoked by logout, with no newer row, is
simply rejected.) The consequence for clients: refreshes must be single-flight; two tabs racing
with the same token log the session out, which is the intended reuse-detection behaviour.

Lifetimes (approved 2026-12-02): a rotated token is valid for ``refresh_token_ttl_seconds``
(7 days, sliding), but never beyond ``refresh_session_max_seconds`` (30 days) after the family's
first login.

Failures are generic (``InvalidCredentialsError`` / ``InvalidSessionError``). The audit log
records the real reason, never passwords, tokens or hashes.
"""

import ipaddress
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import Database
from app.core.ids import uuid7
from app.core.tenancy import bind_tenant
from app.modules.audit.models import AuditLog
from app.modules.auth.errors import (
    InvalidCredentialsError,
    InvalidSessionError,
    LoginThrottledError,
)
from app.modules.auth.models import AuthSession
from app.modules.auth.passwords import PasswordHasher
from app.modules.auth.throttle import LoginThrottle, ThrottleKeys
from app.modules.auth.tokens import (
    AccessTokenService,
    hash_refresh_token,
    is_well_formed_refresh_token,
    new_refresh_token,
)
from app.modules.users.models import Role, User

_SLUG = re.compile(r"^[a-z0-9-]{3,40}$")
MAX_EMAIL_LENGTH = 254
MAX_USER_AGENT_LENGTH = 512


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class AuthTokens:
    access_token: str
    access_expires_at: datetime
    refresh_token: str  # give to the client (httpOnly cookie); never store or log it
    refresh_expires_at: datetime
    user_id: uuid.UUID
    organization_id: uuid.UUID
    session_id: uuid.UUID


def _inet(ip: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not ip:
        return None
    try:
        return ipaddress.ip_address(ip)
    except ValueError:
        return None


def _audit(
    session: AsyncSession,
    *,
    action: str,
    organization_id: uuid.UUID | None,
    actor_user_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    ip: str | None = None,
    now: datetime,
    **details: Any,
) -> None:
    session.add(
        AuditLog(
            id=uuid7(),
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            ip=_inet(ip),
            details=details,
            created_at=now,
        )
    )


class AuthService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        *,
        redis: Redis | None = None,
        throttle: LoginThrottle | None = None,
        hasher: PasswordHasher | None = None,
        tokens: AccessTokenService | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._db = database
        self._settings = settings
        self._throttle = throttle or LoginThrottle(settings, redis)
        self._hasher = hasher or PasswordHasher(settings)
        self._tokens = tokens or AccessTokenService(settings)
        self._clock = clock
        self._refresh_ttl = timedelta(seconds=settings.refresh_token_ttl_seconds)
        self._family_max = timedelta(seconds=settings.refresh_session_max_seconds)

    # ----------------------------------------------------------------------------- login

    async def authenticate(
        self,
        org_slug: str,
        email: str,
        password: str,
        *,
        client_ip: str | None = None,
        user_agent: str | None = None,
    ) -> AuthTokens:
        keys = self._throttle.keys(org_slug, email, client_ip)
        wait = await self._throttle.retry_after(keys)
        if wait > 0:
            raise LoginThrottledError(wait)

        now = self._clock()
        email = email.strip()
        org_id = await self._resolve_organization(org_slug)
        if org_id is None or len(email) > MAX_EMAIL_LENGTH:
            self._hasher.verify_dummy()
            await self._login_failed(keys, None, None, "unknown_organization", client_ip, now)
            raise InvalidCredentialsError()

        async with self._db.sessionmaker() as session:
            bind_tenant(session, org_id)
            user = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one_or_none()
            if user is None:
                self._hasher.verify_dummy()
                reason: str | None = "unknown_user"
            else:
                result = self._hasher.verify(password, user.password_hash)
                if not result.valid:
                    reason = "wrong_password"
                elif user.status != "active":
                    reason = "disabled_user"
                else:
                    reason = None

            if reason is not None or user is None:
                if user is not None:
                    await session.execute(
                        update(User)
                        .where(User.id == user.id)
                        .values(failed_login_count=User.failed_login_count + 1)
                    )
                await session.commit()
                await self._login_failed(
                    keys,
                    org_id,
                    user.id if user else None,
                    reason or "unknown_user",
                    client_ip,
                    now,
                )
                raise InvalidCredentialsError()

            if result.new_hash is not None:  # parameters changed since this hash was made
                user.password_hash = result.new_hash
            user.failed_login_count = 0
            user.last_login_at = now
            tokens = await self._start_session(
                session,
                user,
                family_id=uuid7(),
                family_end=now + self._family_max,
                now=now,
                client_ip=client_ip,
                user_agent=user_agent,
            )
            _audit(
                session,
                action="login_success",
                organization_id=org_id,
                actor_user_id=user.id,
                entity_type="auth_session",
                entity_id=tokens.session_id,
                ip=client_ip,
                now=now,
                rehashed=result.new_hash is not None,
            )
            await session.commit()

        await self._throttle.record_success(keys)
        return tokens

    async def _login_failed(
        self,
        keys: ThrottleKeys,
        org_id: uuid.UUID | None,
        user_id: uuid.UUID | None,
        reason: str,
        client_ip: str | None,
        now: datetime,
    ) -> None:
        outcome = await self._throttle.record_failure(keys)
        async with self._db.sessionmaker() as session:
            if org_id is not None:
                bind_tenant(session, org_id)
            # Unknown organisation: organization_id NULL (a pre-auth event the app cannot read).
            _audit(
                session,
                action="login_failed",
                organization_id=org_id,
                entity_type="user" if user_id else None,
                entity_id=user_id,
                ip=client_ip,
                now=now,
                reason=reason,
            )
            if outcome.newly_blocked:
                _audit(
                    session,
                    action="login_throttled",
                    organization_id=org_id,
                    entity_type="user" if user_id else None,
                    entity_id=user_id,
                    ip=client_ip,
                    now=now,
                    retry_after_seconds=outcome.retry_after_seconds,
                )
            await session.commit()

    # ----------------------------------------------------------------------------- refresh

    async def refresh(
        self, refresh_token: str, *, client_ip: str | None = None, user_agent: str | None = None
    ) -> AuthTokens:
        if not is_well_formed_refresh_token(refresh_token):
            raise InvalidSessionError()
        token_hash = hash_refresh_token(refresh_token)
        org_id = await self._resolve_session_organization(token_hash)
        if org_id is None:
            raise InvalidSessionError()
        now = self._clock()

        async with self._db.sessionmaker() as session:
            bind_tenant(session, org_id)
            row = (
                await session.execute(
                    select(AuthSession)
                    .where(AuthSession.refresh_token_hash == token_hash)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                raise InvalidSessionError()

            if row.revoked_at is not None:
                if await self._has_newer_rotation(session, row):
                    await self._revoke_family(session, row, now, client_ip)
                    await session.commit()
                raise InvalidSessionError()

            family_start = (
                await session.execute(
                    select(func.min(AuthSession.created_at)).where(
                        AuthSession.family_id == row.family_id
                    )
                )
            ).scalar_one()
            family_end = family_start + self._family_max
            user = await session.get(User, row.user_id)
            if (
                row.expires_at <= now
                or family_end <= now
                or user is None
                or user.status != "active"
            ):
                row.revoked_at = now
                await session.commit()
                raise InvalidSessionError()

            row.revoked_at = now
            tokens = await self._start_session(
                session,
                user,
                family_id=row.family_id,
                family_end=family_end,
                now=now,
                client_ip=client_ip,
                user_agent=user_agent,
            )
            await session.commit()
        return tokens

    async def _has_newer_rotation(self, session: AsyncSession, row: AuthSession) -> bool:
        newer = await session.execute(
            select(AuthSession.id)
            .where(
                AuthSession.family_id == row.family_id,
                AuthSession.id != row.id,
                AuthSession.created_at >= row.created_at,
            )
            .limit(1)
        )
        return newer.first() is not None

    async def _revoke_family(
        self, session: AsyncSession, row: AuthSession, now: datetime, client_ip: str | None
    ) -> None:
        revoked = await session.execute(
            update(AuthSession)
            .where(AuthSession.family_id == row.family_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now)
            .returning(AuthSession.id)
        )
        _audit(
            session,
            action="refresh_token_reuse_detected",
            organization_id=row.organization_id,
            actor_user_id=row.user_id,
            entity_type="auth_session",
            entity_id=row.id,
            ip=client_ip,
            now=now,
            family_id=str(row.family_id),
            sessions_revoked=len(revoked.all()),
        )

    # ------------------------------------------------------------------- logout / revocation

    async def logout(self, refresh_token: str, *, client_ip: str | None = None) -> None:
        """Revoke the session of this refresh token. Idempotent; never reveals anything."""
        if not is_well_formed_refresh_token(refresh_token):
            return
        token_hash = hash_refresh_token(refresh_token)
        org_id = await self._resolve_session_organization(token_hash)
        if org_id is None:
            return
        now = self._clock()
        async with self._db.sessionmaker() as session:
            bind_tenant(session, org_id)
            revoked = (
                await session.execute(
                    update(AuthSession)
                    .where(
                        AuthSession.refresh_token_hash == token_hash,
                        AuthSession.revoked_at.is_(None),
                    )
                    .values(revoked_at=now)
                    .returning(AuthSession.id, AuthSession.user_id)
                )
            ).first()
            if revoked is not None:
                _audit(
                    session,
                    action="logout",
                    organization_id=org_id,
                    actor_user_id=revoked.user_id,
                    entity_type="auth_session",
                    entity_id=revoked.id,
                    ip=client_ip,
                    now=now,
                )
            await session.commit()

    async def revoke_all_sessions(
        self,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID | None = None,
        reason: str,
    ) -> int:
        """Revoke every active session of a user (deactivation, role change; FR-1.6)."""
        now = self._clock()
        async with self._db.sessionmaker() as session:
            bind_tenant(session, organization_id)
            revoked = (
                await session.execute(
                    update(AuthSession)
                    .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
                    .values(revoked_at=now)
                    .returning(AuthSession.id)
                )
            ).all()
            _audit(
                session,
                action="sessions_revoked",
                organization_id=organization_id,
                actor_user_id=actor_user_id,
                entity_type="user",
                entity_id=user_id,
                now=now,
                reason=reason,
                count=len(revoked),
            )
            await session.commit()
        return len(revoked)

    # --------------------------------------------------------------------------- helpers

    async def _start_session(
        self,
        session: AsyncSession,
        user: User,
        *,
        family_id: uuid.UUID,
        family_end: datetime,
        now: datetime,
        client_ip: str | None,
        user_agent: str | None,
    ) -> AuthTokens:
        role = (await session.execute(select(Role.key).where(Role.id == user.role_id))).scalar_one()
        refresh_token, refresh_hash = new_refresh_token()
        expires = min(now + self._refresh_ttl, family_end)
        row = AuthSession(
            id=uuid7(),
            organization_id=user.organization_id,
            user_id=user.id,
            refresh_token_hash=refresh_hash,
            family_id=family_id,
            expires_at=expires,
            user_agent=(user_agent or None) and user_agent[:MAX_USER_AGENT_LENGTH],
            ip=_inet(client_ip),
            created_at=now,
        )
        session.add(row)
        access = self._tokens.issue(
            user_id=user.id,
            organization_id=user.organization_id,
            role=role,
            session_id=row.id,
            permissions_version=user.permissions_version,
            now=now,
        )
        return AuthTokens(
            access_token=access.token,
            access_expires_at=access.expires_at,
            refresh_token=refresh_token,
            refresh_expires_at=expires,
            user_id=user.id,
            organization_id=user.organization_id,
            session_id=row.id,
        )

    async def _resolve_organization(self, org_slug: str) -> uuid.UUID | None:
        slug = org_slug.strip().lower()
        if not _SLUG.fullmatch(slug):
            return None
        async with self._db.sessionmaker() as session:  # no tenant bound: resolver only
            found = await session.execute(
                text("SELECT id FROM auth_resolve_organization(:slug)"), {"slug": slug}
            )
            org_id: uuid.UUID | None = found.scalar_one_or_none()
            return org_id

    async def _resolve_session_organization(self, token_hash: bytes) -> uuid.UUID | None:
        async with self._db.sessionmaker() as session:  # no tenant bound: resolver only
            found = await session.execute(
                text("SELECT auth_resolve_session_organization(:hash)"), {"hash": token_hash}
            )
            org_id: uuid.UUID | None = found.scalar_one()
            return org_id
