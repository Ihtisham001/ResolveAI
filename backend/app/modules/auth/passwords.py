"""Password hashing with Argon2id (SECURITY_DESIGN.md §2).

* ``pwdlib`` + ``argon2-cffi``. Only Argon2id is accepted: an ``argon2i``/``argon2d`` hash or any
  other format is treated as invalid, never verified (the users table also rejects them).
* Parameters come from settings and can never go below the OWASP floor (see ``Settings``).
* ``verify`` compares in constant time inside argon2 and tells the caller when the stored hash
  uses outdated parameters, so the login flow can re-hash with the current ones.
* ``verify_dummy`` spends the same work when there is no user to check against, so response
  timing does not reveal whether an account exists.
* Passwords and hashes are never logged or put into exception messages.

The password *policy* (min length, common-password list) is applied where new passwords are
accepted (P2-T3); this module only enforces a maximum length to bound hashing cost.
"""

import secrets
from dataclasses import dataclass

from pwdlib.exceptions import PwdlibError
from pwdlib.hashers.argon2 import Argon2Hasher

from app.core.config import Settings

# Argon2 pre-hashes long input, so this is not a security limit but a resource bound: it stops
# multi-megabyte "passwords" from being processed at all. NIST 800-63B asks for at least 64.
MAX_PASSWORD_BYTES = 1024
ARGON2ID_PREFIX = "$argon2id$"


class PasswordTooLongError(ValueError):
    def __init__(self) -> None:
        super().__init__(f"password exceeds {MAX_PASSWORD_BYTES} bytes")


@dataclass(frozen=True)
class VerifyResult:
    valid: bool
    # Set when the password was valid but the stored hash uses different parameters: store this.
    new_hash: str | None = None


class PasswordHasher:
    def __init__(self, settings: Settings) -> None:
        self._hasher = Argon2Hasher(
            time_cost=settings.argon2_time_cost,
            memory_cost=settings.argon2_memory_cost_kib,
            parallelism=settings.argon2_parallelism,
        )
        # A real hash of a random value with the current parameters, for verify_dummy().
        self._dummy_hash = self._hasher.hash(secrets.token_urlsafe(32))

    def hash(self, password: str) -> str:
        if len(password.encode()) > MAX_PASSWORD_BYTES:
            raise PasswordTooLongError()
        return self._hasher.hash(password)

    def verify(self, password: str, stored_hash: str) -> VerifyResult:
        if len(password.encode()) > MAX_PASSWORD_BYTES:
            self.verify_dummy()
            return VerifyResult(valid=False)
        if not stored_hash.startswith(ARGON2ID_PREFIX):
            self.verify_dummy()
            return VerifyResult(valid=False)
        try:
            valid = self._hasher.verify(password, stored_hash)
        except PwdlibError:  # malformed hash: never an error path that reveals details
            self.verify_dummy()
            return VerifyResult(valid=False)
        if valid and self._hasher.check_needs_rehash(stored_hash):
            return VerifyResult(valid=True, new_hash=self._hasher.hash(password))
        return VerifyResult(valid=valid)

    def verify_dummy(self) -> None:
        """Do the work of one verification and discard the result (timing equalisation)."""
        self._hasher.verify("not the password", self._dummy_hash)
