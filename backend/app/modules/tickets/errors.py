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


class FeedbackExistsError(ConflictError):
    def __init__(self) -> None:
        super().__init__("This ticket has already been rated.")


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


# ------------------------------------------------------------------ attachments (P3-T5)


class UploadFieldError(AppError):
    """A field or file of an upload the API does not accept (same shape as validation errors;
    the rejected value is never echoed)."""

    status_code = 422
    error_type = "validation-error"
    title = "Validation error"

    def __init__(self, loc: list[str | int], message: str, kind: str = "value_error") -> None:
        errors: list[dict[str, Any]] = [{"loc": loc, "msg": message, "type": kind}]
        super().__init__("The request contains invalid data.", errors=errors)


class ContentTooLargeError(AppError):
    """A file, the files together, or the whole request is over its limit (RFC 9110 §15.5.14)."""

    status_code = 413
    error_type = "content-too-large"
    title = "Content too large"

    def __init__(self, message: str, *, loc: list[str | int] | None = None) -> None:
        errors: list[dict[str, Any]] | None = (
            [{"loc": loc, "msg": message, "type": "too_large"}] if loc is not None else None
        )
        super().__init__(message, errors=errors)


class MalformedUploadError(AppError):
    def __init__(self, detail: str = "The multipart body is malformed.") -> None:
        super().__init__(detail)


class UnsupportedMediaTypeError(AppError):
    status_code = 415
    error_type = "unsupported-media-type"
    title = "Unsupported media type"

    def __init__(self) -> None:
        super().__init__("Send application/json, or multipart/form-data to attach files.")


class AttachmentsDisabledError(AppError):
    """RESOLVEAI_ATTACHMENTS_ENABLED=false: requests with files are refused (D-07)."""

    status_code = 403
    error_type = "attachments-disabled"
    title = "Attachments disabled"

    def __init__(self) -> None:
        super().__init__("File attachments are turned off on this server. Send the request "
                         "without files.")  # fmt: skip


class AttachmentStorageUnavailableError(AppError):
    status_code = 503
    error_type = "service-unavailable"
    title = "Service unavailable"

    def __init__(self) -> None:
        super().__init__("Attachment storage is not available.")
