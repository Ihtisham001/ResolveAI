"""Password policy for new passwords (SECURITY_DESIGN.md §2; NIST SP 800-63B).

* at least 12 characters (Unicode code points, after NFKC normalisation);
* at most 1024 bytes (bounded hashing cost; see ``passwords.MAX_PASSWORD_BYTES``);
* not a commonly used password (bundled list derived from SecLists; see ``data/README.md``);
* not the account's own email, the email's local part, or the organisation slug.

No composition rules (upper/lower/digit/symbol), as NIST advises. Messages never echo the password.
Only applied where a password is *chosen* (signup, registration, later: invitation acceptance and
reset), never at login.
"""

import unicodedata
from functools import lru_cache
from pathlib import Path

from app.modules.auth.passwords import MAX_PASSWORD_BYTES

MIN_PASSWORD_LENGTH = 12
_COMMON_PASSWORDS_FILE = Path(__file__).parent / "data" / "common_passwords_12plus.txt"


def _normalise(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


@lru_cache(maxsize=1)
def common_passwords() -> frozenset[str]:
    lines = _COMMON_PASSWORDS_FILE.read_text(encoding="utf-8").splitlines()
    return frozenset(line for line in lines if line)


def password_policy_violation(password: str, *, email: str, org_slug: str) -> str | None:
    """Return a human-readable reason the password is not allowed, or None if it is fine."""
    normalised = _normalise(password)
    if len(unicodedata.normalize("NFKC", password)) < MIN_PASSWORD_LENGTH:
        return f"Use at least {MIN_PASSWORD_LENGTH} characters."
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        return f"Use at most {MAX_PASSWORD_BYTES} bytes."
    if normalised in common_passwords():
        return "This password is too common. Choose a less predictable one."
    email_normalised = _normalise(email.strip())
    personal = {email_normalised, email_normalised.split("@", 1)[0], _normalise(org_slug.strip())}
    if normalised in personal:
        return "Do not use your email address or organisation name as the password."
    return None
