"""Request dependencies for authenticated endpoints (P2-T4; SECURITY_DESIGN.md §3 and §4).

Typical use in a domain router:

    @router.get("/tickets/{ticket_id}", dependencies=[require("tickets.read.all")])
    async def get_ticket(ticket_id: UUID, context: CurrentContext, db: TenantDb) -> ...:
        return await TicketService(TicketRepository(db, context)).get(ticket_id)

* ``CurrentContext``: the caller's ``TenantContext`` (401 without a valid, current access token).
* ``require(*keys)``: 403 unless the caller holds every listed permission. Unknown keys are a
  programming error and fail when the route is defined.
* ``TenantDb``: the request's unit-of-work session (committed after the endpoint returns, rolled
  back on error), already bound to the caller's organisation, so RLS applies to every query.

FastAPI caches dependencies per request, so the token is verified once however many of these an
endpoint uses. The organisation always comes from the verified token, never from the path, query
or body (API_DESIGN.md "Conventions").
"""

from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.params import Depends as DependsParam
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.client_ip import client_ip
from app.core.config import Settings, get_settings
from app.core.database import DbSession
from app.core.tenancy import TenantContext, bind_tenant
from app.modules.auth.errors import (
    AuthUnavailableError,
    NotAuthenticatedError,
    PermissionDeniedError,
)
from app.modules.auth.permissions import PERMISSIONS
from app.modules.auth.service import AuthService

SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_auth_service(request: Request) -> AuthService:
    service: AuthService | None = getattr(request.app.state, "auth", None)
    if service is None:
        raise AuthUnavailableError()
    return service


Auth = Annotated[AuthService, Depends(get_auth_service)]


async def current_context(
    service: Auth, authorization: Annotated[str | None, Header()] = None
) -> TenantContext:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise NotAuthenticatedError()
    return await service.authenticate_access_token(token.strip())


CurrentContext = Annotated[TenantContext, Depends(current_context)]


def request_client_ip(request: Request, settings: SettingsDep) -> str | None:
    """Client address, trusting X-Forwarded-For only from RESOLVEAI_TRUSTED_PROXIES."""
    return client_ip(request, settings.trusted_proxy_networks)


ClientIp = Annotated[str | None, Depends(request_client_ip)]


def require(*permissions: str) -> DependsParam:
    """Dependency that allows the request only if the caller holds all ``permissions``.

    Use in ``dependencies=[require(...)]`` or as a parameter default. 401 comes first (no valid
    token), then 403 (valid token, missing permission). Resources the caller cannot see must still
    be answered with 404 by the service (API_DESIGN.md), which this dependency cannot know about.
    """
    if not permissions:
        raise ValueError("require() needs at least one permission")
    unknown = sorted(set(permissions) - PERMISSIONS)
    if unknown:
        raise ValueError(f"unknown permission(s): {', '.join(unknown)}")
    needed = frozenset(permissions)

    async def check(context: CurrentContext) -> TenantContext:
        if not needed <= context.permissions:
            raise PermissionDeniedError()
        return context

    check.__name__ = f"require_{'_'.join(sorted(needed)).replace('.', '_')}"
    dependency: DependsParam = Depends(check)
    return dependency


async def get_tenant_session(session: DbSession, context: CurrentContext) -> AsyncSession:
    """The request's session, bound to the caller's organisation before any SQL runs."""
    bind_tenant(session, context.organization_id)
    return session


TenantDb = Annotated[AsyncSession, Depends(get_tenant_session)]

__all__ = [
    "Auth",
    "ClientIp",
    "CurrentContext",
    "SettingsDep",
    "TenantDb",
    "current_context",
    "get_auth_service",
    "get_tenant_session",
    "request_client_ip",
    "require",
]
