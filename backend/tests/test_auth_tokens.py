import base64
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest

from app.modules.auth.tokens import (
    REQUIRED_CLAIMS,
    AccessTokenService,
    AuthNotConfiguredError,
    InvalidAccessTokenError,
    hash_refresh_token,
    is_well_formed_refresh_token,
    new_refresh_token,
)
from tests.auth_support import auth_settings
from tests.conftest import make_settings

SETTINGS = auth_settings()
SECRET = SETTINGS.jwt_secret.get_secret_value() if SETTINGS.jwt_secret else ""
USER, ORG, SID = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


@pytest.fixture
def service() -> AccessTokenService:
    return AccessTokenService(SETTINGS)


def issue(service: AccessTokenService, now: datetime | None = None, **overrides: Any) -> str:
    values: dict[str, Any] = {
        "user_id": USER,
        "organization_id": ORG,
        "role": "agent",
        "session_id": SID,
        "permissions_version": 3,
        "now": now or datetime.now(UTC),
        **overrides,
    }
    return service.issue(**values).token


def valid_claims(**overrides: Any) -> dict[str, Any]:
    now = int(datetime.now(UTC).timestamp())
    claims: dict[str, Any] = {
        "iss": "resolveai-api",
        "aud": "resolveai",
        "sub": str(USER),
        "org": str(ORG),
        "role": "agent",
        "sid": str(SID),
        "pv": 3,
        "typ": "access",
        "iat": now,
        "nbf": now,
        "exp": now + 900,
        "jti": str(uuid.uuid4()),
        **overrides,
    }
    return {key: value for key, value in claims.items() if value is not None}


def forge(claims: dict[str, Any], key: str = SECRET, algorithm: str = "HS256") -> str:
    return jwt.encode(claims, key, algorithm=algorithm)


# ------------------------------------------------------------------------------ acceptance


def test_valid_token_round_trips_identity_and_permissions_version(
    service: AccessTokenService,
) -> None:
    claims = service.verify(issue(service))
    assert (claims.user_id, claims.organization_id, claims.session_id) == (USER, ORG, SID)
    assert (claims.role, claims.permissions_version) == ("agent", 3)
    assert claims.expires_at - claims.issued_at == timedelta(minutes=15)


def test_token_header_and_claims_are_as_designed(service: AccessTokenService) -> None:
    token = issue(service)
    assert jwt.get_unverified_header(token) == {"alg": "HS256", "typ": "JWT"}
    assert set(jwt.decode(token, options={"verify_signature": False})) == set(REQUIRED_CLAIMS)


def test_hand_built_token_with_all_claims_is_accepted(service: AccessTokenService) -> None:
    assert service.verify(forge(valid_claims())).permissions_version == 3


# ------------------------------------------------------------------------------- rejection


def test_expired_token_is_rejected(service: AccessTokenService) -> None:
    token = issue(service, now=datetime.now(UTC) - timedelta(minutes=16))
    with pytest.raises(InvalidAccessTokenError) as raised:
        service.verify(token)
    assert isinstance(raised.value.__cause__, jwt.ExpiredSignatureError)


def test_token_issued_in_the_future_is_rejected(service: AccessTokenService) -> None:
    with pytest.raises(InvalidAccessTokenError):
        service.verify(issue(service, now=datetime.now(UTC) + timedelta(minutes=5)))


def test_wrong_signature_is_rejected(service: AccessTokenService) -> None:
    with pytest.raises(InvalidAccessTokenError):
        service.verify(forge(valid_claims(), key=secrets.token_hex(32)))


def test_tampered_payload_is_rejected(service: AccessTokenService) -> None:
    header, payload, signature = issue(service).split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
    claims["role"] = "admin"
    tampered = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    with pytest.raises(InvalidAccessTokenError):
        service.verify(f"{header}.{tampered}.{signature}")


@pytest.mark.parametrize(
    ("claim", "value"),
    [("iss", "someone-else"), ("aud", "other-audience"), ("aud", ["resolveai", "other"])],
)
def test_wrong_issuer_or_audience_is_rejected(
    service: AccessTokenService, claim: str, value: object
) -> None:
    with pytest.raises(InvalidAccessTokenError):
        service.verify(forge(valid_claims(**{claim: value})))


@pytest.mark.parametrize("typ", ["refresh", "id", "", "ACCESS"])
def test_wrong_token_type_is_rejected(service: AccessTokenService, typ: str) -> None:
    with pytest.raises(InvalidAccessTokenError):
        service.verify(forge(valid_claims(typ=typ)))


@pytest.mark.parametrize("algorithm", ["HS384", "HS512"])
def test_other_hmac_algorithms_with_the_same_key_are_rejected(
    service: AccessTokenService, algorithm: str
) -> None:
    with pytest.raises(InvalidAccessTokenError):
        service.verify(forge(valid_claims(), algorithm=algorithm))


def test_unsigned_alg_none_token_is_rejected(service: AccessTokenService) -> None:
    def b64(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    token = f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64(valid_claims())}."
    with pytest.raises(InvalidAccessTokenError):
        service.verify(token)


def test_asymmetric_algorithm_confusion_is_rejected(service: AccessTokenService) -> None:
    """An RS256 header must never make the verifier switch algorithms."""

    def b64(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    signing_input = f"{b64({'alg': 'RS256', 'typ': 'JWT'})}.{b64(valid_claims())}"
    import hmac

    signature = hmac.new(SECRET.encode(), signing_input.encode(), "sha256").digest()
    token = f"{signing_input}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode()}"
    with pytest.raises(InvalidAccessTokenError):
        service.verify(token)


@pytest.mark.parametrize("missing", REQUIRED_CLAIMS)
def test_every_claim_is_required(service: AccessTokenService, missing: str) -> None:
    claims = valid_claims()
    del claims[missing]
    with pytest.raises(InvalidAccessTokenError):
        service.verify(forge(claims))


@pytest.mark.parametrize(
    ("claim", "value"),
    [
        ("sub", "not-a-uuid"),
        ("org", 12345),
        ("sid", ""),
        ("jti", None),
        ("role", "Admin"),
        ("role", ["admin"]),
        ("pv", 0),
        ("pv", -1),
        ("pv", "3"),
        ("pv", True),
        ("pv", 1.5),
    ],
)
def test_malformed_custom_claims_are_rejected(
    service: AccessTokenService, claim: str, value: object
) -> None:
    claims = valid_claims()
    claims[claim] = value
    if value is None:
        del claims[claim]
    with pytest.raises(InvalidAccessTokenError):
        service.verify(forge(claims))


@pytest.mark.parametrize("token", ["", "abc", "a.b.c", "a.b", "....", "Bearer x.y.z"])
def test_garbage_is_rejected(service: AccessTokenService, token: str) -> None:
    with pytest.raises(InvalidAccessTokenError):
        service.verify(token)


def test_permissions_version_is_carried_for_staleness_checks(service: AccessTokenService) -> None:
    old = service.verify(issue(service, permissions_version=1))
    new = service.verify(issue(service, permissions_version=2))
    # P2-T4 compares the claim with users.permissions_version; a bump makes old tokens stale.
    assert (old.permissions_version, new.permissions_version) == (1, 2)


def test_error_message_does_not_explain_the_failure(service: AccessTokenService) -> None:
    with pytest.raises(InvalidAccessTokenError) as raised:
        service.verify(forge(valid_claims(typ="refresh")))
    assert str(raised.value) == "invalid access token"


# --------------------------------------------------------------------------- configuration


def test_service_refuses_to_start_without_a_secret() -> None:
    with pytest.raises(AuthNotConfiguredError):
        AccessTokenService(make_settings())


def test_short_secrets_are_rejected_by_settings() -> None:
    with pytest.raises(ValueError, match="at least 32 bytes"):
        auth_settings(jwt_secret="x" * 31)


@pytest.mark.parametrize("placeholder", ["change-me-jwt-secret", "change-me" + "x" * 40])
def test_the_env_example_placeholder_is_rejected_with_a_clear_message(placeholder: str) -> None:
    with pytest.raises(ValueError, match="placeholder"):
        auth_settings(jwt_secret=placeholder)


def test_production_requires_a_secret() -> None:
    with pytest.raises(ValueError, match="JWT_SECRET is required in production"):
        make_settings(environment="production", database_url="postgresql+psycopg://u:p@h/d_test")


def test_secret_is_not_exposed_in_settings_repr() -> None:
    assert SECRET not in repr(SETTINGS)
    assert SECRET not in str(SETTINGS.model_dump())


# ---------------------------------------------------------------------------- refresh tokens


def test_refresh_tokens_are_random_256_bit_and_hashed_with_sha256() -> None:
    tokens = {new_refresh_token() for _ in range(1000)}
    assert len(tokens) == 1000
    token, digest = next(iter(tokens))
    assert len(base64.urlsafe_b64decode(token + "=")) == 32
    assert len(digest) == 32
    assert digest == hash_refresh_token(token)
    assert token.encode() not in digest


@pytest.mark.parametrize("token", ["", "short", "x" * 44, "x" * 42 + "!", "a" * 42 + "=", "é" * 43])
def test_malformed_refresh_tokens_are_recognised_without_lookup(token: str) -> None:
    assert is_well_formed_refresh_token(token) is False
    assert is_well_formed_refresh_token(new_refresh_token()[0]) is True
