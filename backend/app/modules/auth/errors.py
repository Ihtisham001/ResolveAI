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
        super().__init__("Too many failed login attempts. Try again later.")
        self.retry_after_seconds = max(retry_after_seconds, 1)


class InvalidSessionError(AppError):
    """Refresh token unknown, malformed, expired, revoked or reused."""

    status_code = 401
    error_type = "invalid-session"
    title = "Session expired"

    def __init__(self) -> None:
        super().__init__("The session is no longer valid. Please log in again.")
