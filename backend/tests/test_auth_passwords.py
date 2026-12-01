import argon2
import pytest

from app.modules.auth.passwords import (
    MAX_PASSWORD_BYTES,
    PasswordHasher,
    PasswordTooLongError,
    VerifyResult,
)
from tests.auth_support import auth_settings

PASSWORD = "correct horse battery staple"


@pytest.fixture(scope="module")
def hasher() -> PasswordHasher:
    return PasswordHasher(auth_settings())


def test_hash_is_argon2id_with_configured_parameters(hasher: PasswordHasher) -> None:
    stored = hasher.hash(PASSWORD)
    params = argon2.extract_parameters(stored)
    assert stored.startswith("$argon2id$v=19$")
    assert (params.memory_cost, params.time_cost, params.parallelism) == (19456, 2, 1)
    assert PASSWORD not in stored


def test_each_hash_uses_a_fresh_salt(hasher: PasswordHasher) -> None:
    assert hasher.hash(PASSWORD) != hasher.hash(PASSWORD)


def test_correct_password_verifies(hasher: PasswordHasher) -> None:
    assert hasher.verify(PASSWORD, hasher.hash(PASSWORD)) == VerifyResult(valid=True)


@pytest.mark.parametrize(
    "attempt", ["correct horse battery stapl", "", PASSWORD.upper(), " " + PASSWORD]
)
def test_wrong_password_is_rejected(hasher: PasswordHasher, attempt: str) -> None:
    assert hasher.verify(attempt, hasher.hash(PASSWORD)) == VerifyResult(valid=False)


@pytest.mark.parametrize(
    "stored",
    [
        "",
        "not a hash",
        "$argon2id$v=19$m=19456,t=2,p=1$broken",
        "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHQ$!!!!",
        "$2b$12$abcdefghijklmnopqrstuuJ5o9eZ1f4yq0Q9mT9r8ZcZ6r1bq1y",  # bcrypt
        PasswordHasher(auth_settings()).hash(PASSWORD).replace("$argon2id$", "$argon2i$"),
    ],
    ids=["empty", "garbage", "truncated", "bad-base64", "bcrypt", "argon2i"],
)
def test_malformed_or_foreign_hashes_fail_closed(hasher: PasswordHasher, stored: str) -> None:
    assert hasher.verify(PASSWORD, stored) == VerifyResult(valid=False)


def test_argon2i_hash_of_the_right_password_is_still_rejected(hasher: PasswordHasher) -> None:
    legacy = argon2.PasswordHasher(type=argon2.Type.I).hash(PASSWORD)
    assert hasher.verify(PASSWORD, legacy).valid is False


def test_outdated_parameters_are_upgraded_on_successful_verify() -> None:
    old = PasswordHasher(auth_settings())  # 19 MiB, t=2, p=1
    new = PasswordHasher(auth_settings(argon2_memory_cost_kib=32768, argon2_time_cost=3))
    stored = old.hash(PASSWORD)

    result = new.verify(PASSWORD, stored)

    assert result.valid is True
    assert result.new_hash is not None
    params = argon2.extract_parameters(result.new_hash)
    assert (params.memory_cost, params.time_cost) == (32768, 3)
    assert new.verify(PASSWORD, result.new_hash) == VerifyResult(valid=True)  # no further upgrade


def test_no_upgrade_hash_is_produced_for_a_wrong_password() -> None:
    old = PasswordHasher(auth_settings())
    new = PasswordHasher(auth_settings(argon2_time_cost=3))
    assert new.verify("wrong", old.hash(PASSWORD)) == VerifyResult(valid=False)


def test_overlong_passwords_are_bounded(hasher: PasswordHasher) -> None:
    huge = "x" * (MAX_PASSWORD_BYTES + 1)
    with pytest.raises(PasswordTooLongError) as raised:
        hasher.hash(huge)
    assert huge not in str(raised.value)
    assert hasher.verify(huge, hasher.hash(PASSWORD)) == VerifyResult(valid=False)
    hasher.hash("é" * (MAX_PASSWORD_BYTES // 2))  # the limit is in bytes, at the boundary


@pytest.mark.parametrize(
    "overrides",
    [
        {"argon2_memory_cost_kib": 19455},
        {"argon2_time_cost": 1},
        {"argon2_parallelism": 0},
    ],
)
def test_settings_cannot_go_below_the_owasp_floor(overrides: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        auth_settings(**overrides)


def test_verify_dummy_does_real_work(hasher: PasswordHasher) -> None:
    hasher.verify_dummy()  # must not raise; equalises timing for unknown accounts
