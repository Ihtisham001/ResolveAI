"""Invitation acceptance: ``POST /auth/invitations/accept`` (P2-T5; FR-1.5, US-M1).

Pre-authentication flow, like refresh (DATABASE_DESIGN.md §3.6):

1. Shape-check the token, hash it, and **resolve** its organisation with
   ``auth_resolve_invitation_organization(hash)`` (returns only an id).
2. **Bind** that organisation and read the invitation under RLS. Check the password policy (the
   account email and organisation slug are needed for it), then hash the password *outside* any
   transaction (Argon2 is slow; no row lock is held meanwhile).
3. In one transaction: lock the invitation row (``FOR UPDATE``), re-check it is unused and
   unexpired, create the user with the invited email and role, mark the invitation accepted,
   open a session and audit. Two concurrent acceptances of one link: exactly one succeeds.

Unknown, expired, revoked and used links all get the same ``invalid-invitation`` answer.
"""

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.database import Database
from app.core.errors import ConflictError
from app.core.ids import uuid7
from app.core.tenancy import bind_tenant
from app.modules.audit.recorder import record_audit
from app.modules.auth.errors import PasswordPolicyError
from app.modules.auth.models import Invitation
from app.modules.auth.password_policy import password_policy_violation
from app.modules.auth.service import AuthService, AuthTokens
from app.modules.auth.tokens import hash_opaque_token, is_well_formed_opaque_token
from app.modules.organizations.models import Organization
from app.modules.users.errors import InvalidInvitationError
from app.modules.users.models import User


class InvitationAcceptance:
    def __init__(self, auth: AuthService, database: Database) -> None:
        self._auth = auth
        self._db = database

    async def accept(
        self,
        *,
        token: str,
        password: str,
        full_name: str,
        client_ip: str | None,
        user_agent: str | None,
    ) -> AuthTokens:
        if not is_well_formed_opaque_token(token):
            raise InvalidInvitationError()
        token_hash = hash_opaque_token(token)
        async with self._db.sessionmaker() as session:  # no tenant bound: resolver only
            org_id = (
                await session.execute(
                    text("SELECT auth_resolve_invitation_organization(:hash)"), {"hash": token_hash}
                )
            ).scalar_one()
        if org_id is None:
            raise InvalidInvitationError()

        now = self._auth.now()
        async with self._db.sessionmaker() as session:
            bind_tenant(session, org_id)
            row = (
                await session.execute(
                    select(Invitation.email, Organization.slug)
                    .join(Organization, Organization.id == Invitation.organization_id)
                    .where(
                        Invitation.token_hash == token_hash,
                        Invitation.accepted_at.is_(None),
                        Invitation.expires_at > now,
                    )
                )
            ).first()
        if row is None:
            raise InvalidInvitationError()
        email, org_slug = row
        reason = password_policy_violation(password, email=email, org_slug=org_slug)
        if reason is not None:
            raise PasswordPolicyError(reason)
        password_hash = await self._auth.hash_password(password)

        async with self._db.sessionmaker() as session:
            bind_tenant(session, org_id)
            invitation = (
                await session.execute(
                    select(Invitation).where(Invitation.token_hash == token_hash).with_for_update()
                )
            ).scalar_one_or_none()
            now = self._auth.now()
            if invitation is None or invitation.accepted_at is not None:
                raise InvalidInvitationError()
            if invitation.expires_at <= now:
                raise InvalidInvitationError()
            conflict = ConflictError("An account with this email already exists.")
            existing = await session.execute(select(User.id).where(User.email == invitation.email))
            if existing.first() is not None:
                raise conflict
            user = User(
                id=uuid7(),
                organization_id=org_id,
                email=invitation.email,
                password_hash=password_hash,
                full_name=full_name.strip(),
                role_id=invitation.role_id,
                last_login_at=now,
            )
            session.add(user)
            try:
                await session.flush()
            except IntegrityError as error:  # concurrent registration of the same email
                diagnostics = getattr(getattr(error, "orig", None), "diag", None)
                constraint = getattr(diagnostics, "constraint_name", None)
                if constraint == "uq_users_organization_id_email":
                    raise conflict from None
                raise
            invitation.accepted_at = now
            tokens = await self._auth.start_session(
                session, user, now=now, client_ip=client_ip, user_agent=user_agent
            )
            record_audit(
                session,
                organization_id=org_id,
                actor_user_id=user.id,
                action="invitation_accepted",
                entity_type="invitation",
                entity_id=invitation.id,
                client_ip=client_ip,
                now=now,
                invited_by=str(invitation.invited_by),
            )
            await session.commit()
        return tokens
