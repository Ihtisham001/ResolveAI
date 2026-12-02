"""Errors of the ticket service (P3-T3; API_DESIGN.md §4)."""

from typing import Any

from app.core.errors import AppError, ConflictError


class InvalidTransitionError(ConflictError):
    def __init__(self, current: str, target: str) -> None:
        super().__init__(f"A ticket cannot move from {current} to {target}.")


class StaleTicketError(ConflictError):
    def __init__(self) -> None:
        super().__init__(
            "The ticket was changed by someone else. Reload it and try again.",
        )


class TicketClosedError(ConflictError):
    def __init__(self) -> None:
        super().__init__("Closed tickets cannot be changed.")


class PreconditionRequiredError(AppError):
    """Staff ticket changes must name the version they were based on (RFC 6585 §3)."""

    status_code = 428
    error_type = "precondition-required"
    title = "Precondition required"

    def __init__(self) -> None:
        super().__init__(
            'Send the ticket\'s version in the If-Match header (from its ETag, e.g. "3").'
        )


class InvalidIfMatchError(AppError):
    def __init__(self) -> None:
        super().__init__('If-Match must be one ticket version, e.g. "3".')


class FieldError(AppError):
    """A well-formed request that names something unusable (an inactive category, a customer as
    assignee). Same shape as request validation errors; the value is not echoed."""

    status_code = 422
    error_type = "validation-error"
    title = "Validation error"

    def __init__(self, field: str, message: str) -> None:
        errors: list[dict[str, Any]] = [
            {"loc": ["body", field], "msg": message, "type": "value_error"}
        ]
        super().__init__("The request contains invalid data.", errors=errors)


class NoCustomerProfileError(AppError):
    status_code = 403
    error_type = "forbidden"
    title = "Forbidden"

    def __init__(self) -> None:
        super().__init__("Your account has no customer profile in this organisation.")
