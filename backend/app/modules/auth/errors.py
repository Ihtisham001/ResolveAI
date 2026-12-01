"""Authentication errors. Messages are deliberately generic: they never say whether the
organisation or account exists, or why a token was rejected."""

from app.core.errors import AppError


class InvalidCredentialsError(AppError):
    status_code = 401
    error_type = "invalid-credentials"
    title = "Invalid credentials"

    def __init__(self) -> None:
        super().__init__("The organisation, email or password is incorrect.")


class LoginThrottledError(AppError):
    status_code = 429
    error_type = "too-many-requests"
    title = "Too many login attempts"

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = max(retry_after_seconds, 1)
        super().__init__(
            "Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(self.retry_after_seconds)},
        )


class RateLimitedError(AppError):
    status_code = 429
    error_type = "too-many-requests"
    title = "Too many requests"

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = max(retry_after_seconds, 1)
        super().__init__(
            "Too many requests. Try again later.",
            headers={"Retry-After": str(self.retry_after_seconds)},
        )


class NotAuthenticatedError(AppError):
    """Missing, malformed, expired or revoked access token (RFC 6750)."""

    status_code = 401
    error_type = "not-authenticated"
    title = "Not authenticated"

    def __init__(self) -> None:
        super().__init__(
            "A valid access token is required.",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )


class PermissionDeniedError(AppError):
    """Valid caller without the permission the endpoint requires (SECURITY_DESIGN.md §3)."""

    status_code = 403
    error_type = "forbidden"
    title = "Forbidden"

    def __init__(self) -> None:
        super().__init__("You do not have permission to perform this action.")


class CsrfHeaderMissingError(AppError):
    status_code = 403
    error_type = "forbidden"
    title = "Forbidden"

    def __init__(self) -> None:
        super().__init__("This request requires the X-Requested-With: XMLHttpRequest header.")


class PasswordPolicyError(AppError):
    status_code = 422
    error_type = "validation-error"
    title = "Validation error"

    def __init__(self, message: str) -> None:
        super().__init__(
            "The request contains invalid data.",
            errors=[{"loc": ["body", "password"], "msg": message, "type": "password_policy"}],
        )


class AuthUnavailableError(AppError):
    status_code = 503
    error_type = "service-unavailable"
    title = "Service unavailable"

    def __init__(self) -> None:
        super().__init__("Authentication is not configured.")


class InvalidSessionError(AppError):
    """Refresh token unknown, malformed, expired, revoked or reused."""

    status_code = 401
    error_type = "invalid-session"
    title = "Session expired"

    def __init__(self) -> None:
        super().__init__("The session is no longer valid. Please log in again.")
