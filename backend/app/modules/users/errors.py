"""Errors of user management and invitations (P2-T5)."""

from app.core.errors import AppError


class InvalidInvitationError(AppError):
    """One answer for an unknown, expired, revoked or already used invitation link."""

    status_code = 400
    error_type = "invalid-invitation"
    title = "Invalid invitation"

    def __init__(self) -> None:
        super().__init__("This invitation link is invalid, has expired or has already been used.")


class SelfManagementError(AppError):
    status_code = 403
    error_type = "forbidden"
    title = "Forbidden"

    def __init__(self) -> None:
        super().__init__("You cannot change your own role or status. Ask another admin.")


class LastAdminError(AppError):
    status_code = 409
    error_type = "conflict"
    title = "Conflict"

    def __init__(self) -> None:
        super().__init__("The organisation must keep at least one active admin.")
