"""Access tokens (JWT) and refresh tokens (opaque) — SECURITY_DESIGN.md §2.

Access token: HS256 JWT, 15 minutes, claims::

    iss, aud, sub (user id), org (organisation id), role (role key), sid (session id),
    pv (users.permissions_version), typ = "access", iat, nbf, exp, jti

Verification allow-lists exactly one algorithm (HS256) and never reads the algorithm from the
token header, requires every claim, pins issuer and audience, and validates the custom claims'
types. Any failure raises ``InvalidAccessTokenError`` without saying why (the reason is only for
internal logs/tests via ``__cause__``).

Refresh token: 256 random bits, base64url (43 characters). Only its SHA-256 digest is stored
(``auth_sessions.refresh_token_hash``).
"""

import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.core.config import Settings

ALGORITHM = "HS256"
TOKEN_TYPE = "access"  # noqa: S105  (token type label, not a secret)
REQUIRED_CLAIMS = (
    "iss",
    "aud",
    "sub",
    "org",
    "role",
    "sid",
    "pv",
    "typ",
    "iat",
    "nbf",
    "exp",
    "jti",
)
_ROLE_KEY = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_REFRESH_TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")
REFRESH_TOKEN_BYTES = 32


class InvalidAccessTokenError(Exception):
    def __init__(self) -> None:
        super().__init__("invalid access token")


class AuthNotConfiguredError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("RESOLVEAI_JWT_SECRET is not set")


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    organization_id: uuid.UUID
    role: str
    session_id: uuid.UUID
    permissions_version: int
    issued_at: datetime
    expires_at: datetime
    token_id: uuid.UUID


@dataclass(frozen=True)
class IssuedAccessToken:
    token: str
    expires_at: datetime


class AccessTokenService:
    def __init__(self, settings: Settings) -> None:
        if settings.jwt_secret is None:
            raise AuthNotConfiguredError()
        self._key = settings.jwt_secret.get_secret_value()
        self._issuer = settings.jwt_issuer
        self._audience = settings.jwt_audience
        self._ttl = timedelta(seconds=settings.access_token_ttl_seconds)

    def issue(
        self,
        *,
        user_id: uuid.UUID,
        organization_id: uuid.UUID,
        role: str,
        session_id: uuid.UUID,
        permissions_version: int,
        now: datetime,
    ) -> IssuedAccessToken:
        issued = now.replace(microsecond=0)
        expires = issued + self._ttl
        claims: dict[str, Any] = {
            "iss": self._issuer,
            "aud": self._audience,
            "sub": str(user_id),
            "org": str(organization_id),
            "role": role,
            "sid": str(session_id),
            "pv": permissions_version,
            "typ": TOKEN_TYPE,
            "iat": issued,
            "nbf": issued,
            "exp": expires,
            "jti": str(uuid.uuid4()),
        }
        token = jwt.encode(claims, self._key, algorithm=ALGORITHM, headers={"typ": "JWT"})
        return IssuedAccessToken(token=token, expires_at=expires)

    def verify(self, token: str) -> AccessClaims:
        try:
            claims = jwt.decode(
                token,
                self._key,
                algorithms=[ALGORITHM],
                audience=self._audience,
                issuer=self._issuer,
                options={"require": list(REQUIRED_CLAIMS), "strict_aud": True},
            )
            return _parse_claims(claims)
        except (jwt.PyJWTError, ValueError, TypeError, KeyError) as error:
            raise InvalidAccessTokenError() from error


def _parse_claims(claims: dict[str, Any]) -> AccessClaims:
    if claims["typ"] != TOKEN_TYPE:
        raise ValueError("wrong token type")
    role, pv = claims["role"], claims["pv"]
    if not isinstance(role, str) or not _ROLE_KEY.fullmatch(role):
        raise ValueError("invalid role claim")
    # bool is an int subclass: reject it explicitly.
    if not isinstance(pv, int) or isinstance(pv, bool) or pv < 1:
        raise ValueError("invalid pv claim")
    for name in ("sub", "org", "sid", "jti"):
        if not isinstance(claims[name], str):
            raise ValueError(f"invalid {name} claim")
    return AccessClaims(
        user_id=uuid.UUID(claims["sub"]),
        organization_id=uuid.UUID(claims["org"]),
        role=role,
        session_id=uuid.UUID(claims["sid"]),
        permissions_version=pv,
        issued_at=datetime.fromtimestamp(claims["iat"], UTC),
        expires_at=datetime.fromtimestamp(claims["exp"], UTC),
        token_id=uuid.UUID(claims["jti"]),
    )


def new_opaque_token() -> tuple[str, bytes]:
    """Return ``(256-bit URL-safe token for the client, SHA-256 digest for the database)``.

    Used for refresh tokens and invitation tokens. Only the digest is ever stored.
    """
    token = secrets.token_urlsafe(REFRESH_TOKEN_BYTES)
    return token, hash_opaque_token(token)


def hash_opaque_token(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii")).digest()


def is_well_formed_opaque_token(token: str) -> bool:
    """Cheap shape check before any hashing or database work."""
    return bool(_REFRESH_TOKEN.fullmatch(token))


# Refresh-token names used by the session code (same format).
new_refresh_token = new_opaque_token
hash_refresh_token = hash_opaque_token
is_well_formed_refresh_token = is_well_formed_opaque_token
