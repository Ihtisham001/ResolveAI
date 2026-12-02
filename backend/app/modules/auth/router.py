"""Auth endpoints (P2-T3; API_DESIGN.md §2 "Auth & organisations").

* The refresh token travels **only** in an httpOnly, SameSite=Lax cookie restricted to the auth
  path; it is never in a response body. Access tokens are returned in the body (held in memory by
  the frontend) with ``Cache-Control: no-store``.
* Cookie-authenticated endpoints (refresh, logout) require ``X-Requested-With: XMLHttpRequest``
  (SECURITY_DESIGN.md §2 CSRF). Browsers cannot send that header cross-site without a CORS
  preflight, which this API never approves.
* Public endpoints are limited per client IP (10/min by default); failed logins are additionally
  throttled per account and per IP (P2-T2).
* The tenant is never taken from the request for authorisation: login/registration resolve the
  public slug server-side, and authenticated endpoints use the organisation in the verified token.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response, status
from fastapi.responses import JSONResponse

from app.core.config import Settings
from app.core.errors import problem_response
from app.modules.auth.dependencies import Auth, ClientIp, CurrentContext
from app.modules.auth.errors import (
    AuthUnavailableError,
    CsrfHeaderMissingError,
    InvalidSessionError,
    RateLimitedError,
)
from app.modules.auth.invitations import InvitationAcceptance
from app.modules.auth.rate_limit import AuthRateLimiter
from app.modules.auth.registration import RegistrationService
from app.modules.auth.schemas import (
    CustomerRegistrationRequest,
    LoginRequest,
    MeResponse,
    OrganizationSignupRequest,
    TokenResponse,
)
from app.modules.auth.service import AuthService, AuthTokens
from app.modules.users.schemas import InvitationAccept

REFRESH_COOKIE = "resolveai_refresh"
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}

router = APIRouter(prefix="/auth", tags=["auth"])


# ------------------------------------------------------------------------------ dependencies


def get_registration_service(request: Request) -> RegistrationService:
    service: RegistrationService | None = getattr(request.app.state, "registration", None)
    if service is None:
        raise AuthUnavailableError()
    return service


Registration = Annotated[RegistrationService, Depends(get_registration_service)]


async def enforce_rate_limit(request: Request, ip: ClientIp) -> None:
    limiter: AuthRateLimiter | None = getattr(request.app.state, "auth_rate_limiter", None)
    if limiter is None:
        raise AuthUnavailableError()
    retry_after = await limiter.hit(ip)
    if retry_after:
        raise RateLimitedError(retry_after)


def require_csrf_header(
    x_requested_with: Annotated[str | None, Header()] = None,
) -> None:
    if x_requested_with != "XMLHttpRequest":
        raise CsrfHeaderMissingError()


RateLimited = Depends(enforce_rate_limit)
CsrfProtected = Depends(require_csrf_header)


# ---------------------------------------------------------------------------------- helpers


def _cookie_path(settings: Settings) -> str:
    return f"{settings.api_v1_prefix}/auth"


def _set_refresh_cookie(
    response: Response, settings: Settings, tokens: AuthTokens, now: datetime
) -> None:
    response.set_cookie(
        REFRESH_COOKIE,
        tokens.refresh_token,
        max_age=max(int((tokens.refresh_expires_at - now).total_seconds()), 0),
        path=_cookie_path(settings),
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def _clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        REFRESH_COOKIE,
        path=_cookie_path(settings),
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def _token_response(
    tokens: AuthTokens, service: AuthService, status_code: int = status.HTTP_200_OK
) -> JSONResponse:
    now = service.now()
    body = TokenResponse(
        access_token=tokens.access_token,
        expires_in=max(int((tokens.access_expires_at - now).total_seconds()), 0),
        user_id=tokens.user_id,
        organization_id=tokens.organization_id,
    )
    response = JSONResponse(body.model_dump(mode="json"), status_code=status_code, headers=NO_STORE)
    _set_refresh_cookie(response, service.settings, tokens, now)
    return response


# -------------------------------------------------------------------------------- endpoints


@router.post(
    "/organizations",
    status_code=status.HTTP_201_CREATED,
    response_model=TokenResponse,
    dependencies=[RateLimited],
    summary="Create an organisation and its first admin (FR-1.1)",
)
async def create_organization(
    body: OrganizationSignupRequest,
    request: Request,
    registration: Registration,
    service: Auth,
    ip: ClientIp,
) -> JSONResponse:
    tokens = await registration.create_organization(
        organization_name=body.organization_name,
        organization_slug=body.organization_slug,
        full_name=body.full_name,
        email=body.email,
        password=body.password,
        client_ip=ip,
        user_agent=request.headers.get("user-agent"),
    )
    return _token_response(tokens, service, status.HTTP_201_CREATED)


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=TokenResponse,
    dependencies=[RateLimited],
    summary="Customer self-registration on an organisation's portal (FR-1.2)",
)
async def register_customer(
    body: CustomerRegistrationRequest,
    request: Request,
    registration: Registration,
    service: Auth,
    ip: ClientIp,
) -> JSONResponse:
    tokens = await registration.register_customer(
        org_slug=body.org_slug,
        email=body.email,
        password=body.password,
        full_name=body.full_name,
        client_ip=ip,
        user_agent=request.headers.get("user-agent"),
    )
    return _token_response(tokens, service, status.HTTP_201_CREATED)


@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[RateLimited],
    summary="Log in with organisation slug, email and password (FR-1.3)",
)
async def login(body: LoginRequest, request: Request, service: Auth, ip: ClientIp) -> JSONResponse:
    tokens = await service.authenticate(
        body.org_slug,
        body.email,
        body.password,
        client_ip=ip,
        user_agent=request.headers.get("user-agent"),
    )
    return _token_response(tokens, service)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    dependencies=[RateLimited, CsrfProtected],
    summary="Rotate the refresh token (cookie) and issue a new access token (FR-1.4)",
)
async def refresh(request: Request, service: Auth, ip: ClientIp) -> JSONResponse:
    token = request.cookies.get(REFRESH_COOKIE)
    try:
        if not token:
            raise InvalidSessionError()
        tokens = await service.refresh(
            token, client_ip=ip, user_agent=request.headers.get("user-agent")
        )
    except InvalidSessionError as error:
        response = problem_response(
            request,
            status=error.status_code,
            error_type=error.error_type,
            title=error.title,
            detail=error.detail,
            headers=NO_STORE,
        )
        _clear_refresh_cookie(response, service.settings)  # a dead cookie is useless; drop it
        return response
    return _token_response(tokens, service)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[RateLimited, CsrfProtected],
    summary="Revoke the current session (FR-1.4). Always succeeds.",
)
async def logout(request: Request, service: Auth, ip: ClientIp) -> Response:
    token = request.cookies.get(REFRESH_COOKIE)
    if token:
        await service.logout(token, client_ip=ip)
    response = Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE)
    _clear_refresh_cookie(response, service.settings)
    return response


def get_invitation_acceptance(request: Request) -> InvitationAcceptance:
    service: InvitationAcceptance | None = getattr(request.app.state, "invitations", None)
    if service is None:
        raise AuthUnavailableError()
    return service


@router.post(
    "/invitations/accept",
    status_code=status.HTTP_201_CREATED,
    response_model=TokenResponse,
    dependencies=[RateLimited],
    summary="Accept an invitation: create the staff account and log in (FR-1.5)",
)
async def accept_invitation(
    body: InvitationAccept,
    request: Request,
    acceptance: Annotated[InvitationAcceptance, Depends(get_invitation_acceptance)],
    service: Auth,
    ip: ClientIp,
) -> JSONResponse:
    tokens = await acceptance.accept(
        token=body.token,
        password=body.password,
        full_name=body.full_name,
        client_ip=ip,
        user_agent=request.headers.get("user-agent"),
    )
    return _token_response(tokens, service, status.HTTP_201_CREATED)


@router.get("/me", response_model=MeResponse, summary="The authenticated principal")
async def me(context: CurrentContext, service: Auth) -> JSONResponse:
    data = MeResponse.model_validate(await service.describe(context))
    return JSONResponse(data.model_dump(mode="json"), headers=NO_STORE)
