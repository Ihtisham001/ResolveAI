"""Organisation signup (FR-1.1) and customer self-registration (FR-1.2).

Both create the account, open a session and return tokens in ONE transaction, so a failure leaves
nothing half-created.

Tenant context:
* **Signup:** the new organisation's id is generated here (UUIDv7) and bound *before* the insert,
  so RLS ``WITH CHECK`` accepts only that organisation.
* **Registration:** the organisation comes from the public slug via the pre-auth resolver; it is
  then bound server-side. Nothing in the request body selects the tenant.

Account existence: registering an email that already has an account in that organisation returns
409. This reveals that the account exists. It cannot be avoided while registration logs the user
in immediately (US-C1) and there is no email verification (SMTP-based flows are ENH, FR-1.9). The
per-IP rate limit bounds probing.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.client_ip import parse_ip
from app.core.database import Database
from app.core.errors import ConflictError, NotFoundError
from app.core.ids import uuid7
from app.core.tenancy import bind_tenant
from app.modules.audit.models import AuditLog
from app.modules.auth.errors import PasswordPolicyError
from app.modules.auth.password_policy import password_policy_violation
from app.modules.auth.service import AuthService, AuthTokens
from app.modules.customers.models import Customer
from app.modules.organizations.models import Organization
from app.modules.tickets.defaults import seed_ticket_defaults
from app.modules.users.models import Role, User


def _constraint(error: IntegrityError) -> str | None:
    diagnostics = getattr(getattr(error, "orig", None), "diag", None)
    return getattr(diagnostics, "constraint_name", None)


async def _system_role(session: AsyncSession, key: str) -> Role:
    role = (
        await session.execute(select(Role).where(Role.key == key, Role.organization_id.is_(None)))
    ).scalar_one()
    return role


class RegistrationService:
    def __init__(self, auth: AuthService, database: Database) -> None:
        self._auth = auth
        self._db = database

    def _check_policy(self, password: str, *, email: str, org_slug: str) -> None:
        reason = password_policy_violation(password, email=email, org_slug=org_slug)
        if reason is not None:
            raise PasswordPolicyError(reason)

    async def create_organization(
        self,
        *,
        organization_name: str,
        organization_slug: str,
        full_name: str,
        email: str,
        password: str,
        client_ip: str | None,
        user_agent: str | None,
    ) -> AuthTokens:
        if not self._auth.settings.org_signup_enabled:
            raise NotFoundError()  # the feature does not exist on this deployment
        slug, email = organization_slug.strip().lower(), email.strip()
        self._check_policy(password, email=email, org_slug=slug)
        password_hash = await self._auth.hash_password(password)
        now = self._auth.now()
        org_id = uuid7()

        async with self._db.sessionmaker() as session:
            bind_tenant(session, org_id)
            session.add(
                Organization(id=org_id, name=organization_name.strip(), slug=slug, created_at=now)
            )
            try:
                await session.flush()
            except IntegrityError as error:
                if _constraint(error) == "uq_organizations_slug":
                    raise ConflictError("This organisation address is already taken.") from None
                raise
            seed_ticket_defaults(session, org_id, slug)  # categories + numbering (P3-T2)
            admin = await _system_role(session, "admin")
            user = User(
                id=uuid7(),
                organization_id=org_id,
                email=email,
                password_hash=password_hash,
                full_name=full_name.strip(),
                role_id=admin.id,
                last_login_at=now,
            )
            session.add(user)
            await session.flush()
            tokens = await self._auth.start_session(
                session, user, now=now, client_ip=client_ip, user_agent=user_agent
            )
            self._audit(
                session,
                "organization_created",
                org_id,
                user.id,
                "organization",
                org_id,
                client_ip,
                now,
                session_id=str(tokens.session_id),
            )
            await session.commit()
        return tokens

    async def register_customer(
        self,
        *,
        org_slug: str,
        email: str,
        password: str,
        full_name: str,
        client_ip: str | None,
        user_agent: str | None,
    ) -> AuthTokens:
        org_id = await self._auth.resolve_organization(org_slug)
        if org_id is None:
            raise NotFoundError("Organisation not found.")
        email = email.strip()
        self._check_policy(password, email=email, org_slug=org_slug.strip().lower())
        password_hash = await self._auth.hash_password(password)
        now = self._auth.now()
        conflict = ConflictError("An account with this email already exists.")

        async with self._db.sessionmaker() as session:
            bind_tenant(session, org_id)
            exists = await session.execute(select(User.id).where(User.email == email))
            if exists.first() is not None:
                raise conflict
            customer_role = await _system_role(session, "customer")
            user = User(
                id=uuid7(),
                organization_id=org_id,
                email=email,
                password_hash=password_hash,
                full_name=full_name.strip(),
                role_id=customer_role.id,
                last_login_at=now,
            )
            session.add(user)
            try:
                await session.flush()
            except IntegrityError as error:  # concurrent registration of the same email
                if _constraint(error) == "uq_users_organization_id_email":
                    raise conflict from None
                raise

            # An imported customer profile with this email (no login yet) is linked, not duplicated.
            profile = (
                await session.execute(select(Customer).where(Customer.email == email))
            ).scalar_one_or_none()
            if profile is None:
                profile = Customer(
                    id=uuid7(),
                    organization_id=org_id,
                    user_id=user.id,
                    email=email,
                    full_name=full_name.strip(),
                    created_at=now,
                )
                session.add(profile)
                linked = False
            elif profile.user_id is None:
                profile.user_id = user.id
                linked = True
            else:
                raise conflict
            await session.flush()
            tokens = await self._auth.start_session(
                session, user, now=now, client_ip=client_ip, user_agent=user_agent
            )
            self._audit(
                session,
                "customer_registered",
                org_id,
                user.id,
                "customer",
                profile.id,
                client_ip,
                now,
                linked_existing_profile=linked,
            )
            await session.commit()
        return tokens

    @staticmethod
    def _audit(
        session: AsyncSession,
        action: str,
        org_id: Any,
        actor: Any,
        entity_type: str,
        entity_id: Any,
        client_ip: str | None,
        now: Any,
        **details: Any,
    ) -> None:
        session.add(
            AuditLog(
                id=uuid7(),
                organization_id=org_id,
                actor_user_id=actor,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                ip=parse_ip(client_ip),
                details=details,
                created_at=now,
            )
        )
