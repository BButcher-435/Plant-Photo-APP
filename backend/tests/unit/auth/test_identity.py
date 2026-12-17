"""E-mail normalisation, login identities, auth state encoding, errors and constraints."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import UserRole
from app.core.errors import AuthenticationError
from app.core.security import PasswordIssue
from app.model_registry import metadata
from app.modules.auth.enums import UserStatus
from app.modules.auth.service import (
    AUTH_STATE_TOMBSTONE,
    EMAIL_UNIQUE_CONSTRAINT,
    SPECIALTY_CATEGORY_FOREIGN_KEY,
    USERNAME_UNIQUE_CONSTRAINT,
    AccountBannedError,
    AccountFrozenError,
    AuthState,
    AuthToolkit,
    EmailTakenError,
    InvalidCredentialsError,
    InvalidEmailError,
    InvalidRefreshTokenError,
    LoginIdentity,
    NewAccount,
    RefreshTokenReusedError,
    TokenRevokedError,
    UsernameTakenError,
    WeakPasswordError,
    account_key,
    create_account,
    login_identity,
    normalize_email,
)


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("ali@example.org", "ali@example.org"),
        ("  Ali@Example.ORG \t", "Ali@example.org"),
        # NFKC: full-width characters become their plain forms.
        ("\uff41li@example.org", "ali@example.org"),
        # IDNA domains are stored in their Unicode form.
        ("a@xn--exmple-cua.com", "a@exämple.com"),
    ],
)
def test_emails_are_normalised(raw: str, normalized: str) -> None:
    assert normalize_email(raw) == normalized


@pytest.mark.parametrize(
    "raw", ["", "ali", "ali@", "@example.org", "ali@localhost", "ali@example.test", "a b@c.org"]
)
def test_invalid_emails_are_rejected_without_echoing_them(raw: str) -> None:
    with pytest.raises(InvalidEmailError) as error:
        normalize_email(raw)

    assert error.value.code == "invalid_email"
    assert error.value.status_code == 422
    assert error.value.__cause__ is None


def test_login_identities_fold_case_and_hash_the_address() -> None:
    first = login_identity("Ali@Example.org")
    second = login_identity("  ALI@example.ORG ")

    assert first.account_key == second.account_key
    assert first.account_key == hashlib.sha256(b"ali@example.org").hexdigest()
    assert first.email == "Ali@example.org"
    assert "example.org" not in repr(first)


def test_invalid_login_addresses_have_no_email_but_a_stable_key() -> None:
    identity = login_identity(" not-an-address ")

    assert identity == LoginIdentity(email=None, account_key=account_key("not-an-address"))
    assert len(identity.account_key) == 64


def test_auth_state_round_trips_through_json() -> None:
    state = AuthState(UserRole.EXPERT, UserStatus.FROZEN, 7)

    assert AuthState.from_json(state.to_json()) == state
    assert AuthState.from_json(state.to_json().decode()) == state


@pytest.mark.parametrize(
    "raw",
    [
        AUTH_STATE_TOMBSTONE,
        b"",
        b"{}",
        b"[]",
        b'{"role": "admin", "status": "active", "token_version": 1}',
        b'{"role": "user", "status": "gone", "token_version": 1}',
        b'{"role": "user", "status": "active", "token_version": -1}',
        b'{"role": "user", "status": "active", "token_version": true}',
        b'{"role": "user", "status": "active", "token_version": "1"}',
    ],
)
def test_anything_but_a_valid_auth_state_decodes_to_none(raw: bytes) -> None:
    assert AuthState.from_json(raw) is None


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (InvalidEmailError(), 422, "invalid_email"),
        (WeakPasswordError([PasswordIssue.TOO_SHORT]), 422, "weak_password"),
        (EmailTakenError(), 409, "email_taken"),
        (UsernameTakenError(), 409, "username_taken"),
        (InvalidCredentialsError(), 401, "invalid_credentials"),
        (AccountBannedError(), 403, "account_banned"),
        (AccountFrozenError(), 403, "account_frozen"),
        (InvalidRefreshTokenError(), 401, "invalid_refresh_token"),
        (RefreshTokenReusedError(), 401, "refresh_token_reused"),
        (TokenRevokedError(), 401, "token_revoked"),
    ],
)
def test_errors_have_stable_codes(error: Exception, status: int, code: str) -> None:
    assert getattr(error, "status_code", None) == status
    assert getattr(error, "code", None) == code
    if isinstance(error, AuthenticationError):
        assert error.headers["WWW-Authenticate"].startswith("Bearer")


def test_weak_password_lists_the_policy_issues() -> None:
    error = WeakPasswordError([PasswordIssue.TOO_SHORT, PasswordIssue.TOO_COMMON])

    assert error.extensions == {"issues": ["too_short", "too_common"]}


def test_the_constraints_the_service_relies_on_exist() -> None:
    names = {
        constraint.name
        for table in metadata.sorted_tables
        for constraint in table.constraints
        if isinstance(constraint, sa.UniqueConstraint | sa.ForeignKeyConstraint)
    }

    assert {
        EMAIL_UNIQUE_CONSTRAINT,
        USERNAME_UNIQUE_CONSTRAINT,
        SPECIALTY_CATEGORY_FOREIGN_KEY,
    } <= names


def test_account_keys_never_contain_the_address() -> None:
    address = f"{uuid.uuid4().hex}@example.org"

    assert address.split("@", maxsplit=1)[0] not in account_key(address)


class _UniqueViolationError(Exception):
    def __init__(self, constraint_name: str) -> None:
        super().__init__("duplicate key value violates unique constraint")
        self.constraint_name = constraint_name


class _FlushFails:
    """Just enough of an ``AsyncSession`` for ``create_account`` up to its flush."""

    def __init__(self, error: IntegrityError) -> None:
        self._error = error

    async def execute(self, statement: Any) -> Any:
        return SimpleNamespace(scalar_one=lambda: datetime.now(UTC))

    def add(self, instance: object) -> None:
        return None

    async def flush(self) -> None:
        raise self._error


@pytest.mark.parametrize(
    ("constraint", "expected"),
    [(EMAIL_UNIQUE_CONSTRAINT, EmailTakenError), (USERNAME_UNIQUE_CONSTRAINT, UsernameTakenError)],
)
async def test_a_concurrent_duplicate_is_recognised_on_any_link_of_the_error_chain(
    constraint: str, expected: type[Exception]
) -> None:
    # The driver's error reached only through __context__ (implicit chaining)
    # must still give the 409, not a 500.
    adapter_error = RuntimeError("adapter")
    adapter_error.__context__ = _UniqueViolationError(constraint)
    error = IntegrityError("INSERT INTO users ...", {}, adapter_error)
    account = NewAccount(email="someone@example.org", username="someone", display_name=None)

    with pytest.raises(expected):
        await create_account(
            cast(AsyncSession, _FlushFails(error)),
            cast(AuthToolkit, object()),
            account,
            password_hash="argon2-hash",
        )
