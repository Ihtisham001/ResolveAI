"""Outgoing email (P2-T5): SMTP when configured, otherwise disabled.

* Locally Docker Compose points ``RESOLVEAI_SMTP_HOST`` at Mailpit, which catches every message
  (web UI on port 8025); nothing leaves the machine.
* Without an SMTP host, email is disabled and ``send()`` returns False. Callers must still work:
  invitations hand the link to the admin once in the API response instead (approved 2026-12-02).
* Sending never raises: a failure is logged (without recipient or body, which may contain tokens
  or personal data) and reported as False, so a mail outage cannot fail the request after the
  database has committed.

The standard library's ``smtplib`` runs in a worker thread with a timeout, so a slow mail server
never blocks the event loop. Header values are validated by ``email.message.EmailMessage``
(a header containing a line break raises instead of injecting extra headers).
"""

import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

from anyio import to_thread

from app.core.config import Settings
from app.core.logging import get_logger

log = get_logger("app.mailer")


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str


class Mailer(Protocol):
    @property
    def enabled(self) -> bool: ...

    async def send(self, message: OutgoingEmail) -> bool: ...


class DisabledMailer:
    """No SMTP configured: nothing is sent."""

    @property
    def enabled(self) -> bool:
        return False

    async def send(self, message: OutgoingEmail) -> bool:
        return False


class SmtpMailer:
    def __init__(self, settings: Settings) -> None:
        if settings.smtp_host is None:
            raise ValueError("SmtpMailer needs RESOLVEAI_SMTP_HOST")
        self._host = settings.smtp_host
        self._port = settings.smtp_port
        self._username = settings.smtp_username
        self._password = settings.smtp_password
        self._starttls = settings.smtp_starttls
        self._timeout = settings.smtp_timeout_seconds
        self._sender = settings.mail_from

    @property
    def enabled(self) -> bool:
        return True

    def _build(self, message: OutgoingEmail) -> EmailMessage:
        email = EmailMessage()
        email["From"] = self._sender
        email["To"] = message.to
        email["Subject"] = message.subject
        email.set_content(message.text)
        return email

    def _deliver(self, email: EmailMessage) -> None:
        with smtplib.SMTP(self._host, self._port, timeout=self._timeout) as smtp:
            if self._starttls:
                smtp.starttls(context=ssl.create_default_context())
            if self._username and self._password:
                smtp.login(self._username, self._password.get_secret_value())
            smtp.send_message(email)

    async def send(self, message: OutgoingEmail) -> bool:
        try:
            email = self._build(message)
            await to_thread.run_sync(self._deliver, email)
        except (OSError, smtplib.SMTPException, ValueError) as error:
            # Never the recipient or the body: both are sensitive (PII, single-use links).
            log.warning("email_send_failed", error_type=type(error).__name__)
            return False
        return True


def create_mailer(settings: Settings) -> Mailer:
    if settings.smtp_host:
        return SmtpMailer(settings)
    return DisabledMailer()


__all__ = ["DisabledMailer", "Mailer", "OutgoingEmail", "SmtpMailer", "create_mailer"]
