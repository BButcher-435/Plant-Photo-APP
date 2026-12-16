"""``python -m app.cli grant-role | grant-specialty | revoke-specialty``."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest
import sqlalchemy as sa
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app import cli
from app.cli import EXIT_FAILURE, EXIT_NOT_FOUND, EXIT_OK, main
from app.core.config import Settings, get_settings
from app.core.enums import UserRole
from app.modules.auth.enums import RefreshTokenRevokeReason
from app.modules.auth.models import ExpertSpecialty, RefreshToken, User
from app.modules.auth.service import AUTH_STATE_TOMBSTONE
from tests.factories.auth import create_user
from tests.integration.auth.helpers import tokens_of, user_row
from tests.logs import capture_module_logs

pytestmark = pytest.mark.usefixtures("flush_redis")


async def _run(*argv: str) -> tuple[int, list[dict[str, Any]]]:
    """Run the CLI (it owns its event loop, so off this one) and capture its log."""
    with capture_module_logs(cli) as logs:
        code = await asyncio.to_thread(main, list(argv))
    return code, logs


def _events(logs: list[dict[str, Any]]) -> list[str]:
    return [entry["event"] for entry in logs]


async def _specialties(session: AsyncSession, user: User) -> list[str]:
    codes = await session.scalars(
        sa.select(ExpertSpecialty.category_code)
        .where(ExpertSpecialty.user_id == user.id)
        .order_by(ExpertSpecialty.category_code)
    )
    result = list(codes)
    await session.commit()
    return result


async def _cached_state(settings: Settings, user: User) -> bytes | str | None:
    redis = Redis.from_url(settings.redis.url)
    try:
        return await redis.get(f"{settings.redis.key_prefix}:auth:state:{user.id}")
    finally:
        await redis.aclose()


@pytest.fixture
def unreachable_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(
        "CIRCUIF_DATABASE__URL", "postgresql+asyncpg://circuif:circuif@127.0.0.1:1/circuif_test"
    )
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


async def test_grant_role_changes_the_role_and_ends_the_sessions(
    session: AsyncSession, settings: Settings
) -> None:
    user = await create_user(session, specialties=["flower"])
    session.add(
        RefreshToken(
            user_id=user.id,
            family_id=user.id,
            token_hash="a" * 64,
            issued_at=sa.func.now(),
            expires_at=sa.func.now() + sa.text("interval '1 day'"),
        )
    )
    await session.commit()
    assert user.email is not None

    code, logs = await _run("grant-role", "--email", user.email.upper(), "--role", "expert")

    assert code == EXIT_OK
    row = await user_row(session, user.id)
    assert (row.role, row.token_version) == (UserRole.EXPERT, 1)
    (token,) = await tokens_of(session, user.id)
    assert token.revoked_reason is RefreshTokenRevokeReason.ADMIN
    assert await _cached_state(settings, user) == AUTH_STATE_TOMBSTONE
    assert {"event": "role_granted", "user_id": str(user.id), "role": "expert"}.items() <= next(
        entry for entry in logs if entry["event"] == "role_granted"
    ).items()
    assert "expert_without_specialty" not in _events(logs)
    # The address never reaches the log.
    assert user.email not in repr(logs)


async def test_grant_role_is_idempotent(session: AsyncSession, settings: Settings) -> None:
    user = await create_user(session, role=UserRole.MODERATOR)
    assert user.email is not None

    code, logs = await _run("grant-role", "--email", user.email, "--role", "moderator")

    assert code == EXIT_OK
    assert "role_unchanged" in _events(logs)
    row = await user_row(session, user.id)
    assert (row.role, row.token_version) == (UserRole.MODERATOR, 0)
    assert await _cached_state(settings, user) is None


async def test_granting_expert_without_specialties_warns(session: AsyncSession) -> None:
    user = await create_user(session)
    assert user.email is not None

    code, logs = await _run("grant-role", "--email", user.email, "--role", "expert")

    assert code == EXIT_OK
    (warning,) = [entry for entry in logs if entry["event"] == "expert_without_specialty"]
    assert warning["log_level"] == "warning"
    assert warning["user_id"] == str(user.id)


async def test_grant_role_back_to_user(session: AsyncSession) -> None:
    user = await create_user(session, role=UserRole.EXPERT, specialties=["tree"])
    assert user.email is not None

    code, _ = await _run("grant-role", "--email", user.email, "--role", "user")

    assert code == EXIT_OK
    row = await user_row(session, user.id)
    assert (row.role, row.token_version) == (UserRole.USER, 1)


@pytest.mark.parametrize(
    "command", ["grant-role", "grant-specialty", "revoke-specialty"], ids=lambda c: c
)
async def test_unknown_accounts_exit_with_3(session: AsyncSession, command: str) -> None:
    option = ["--role", "expert"] if command == "grant-role" else ["--category", "flower"]

    code, logs = await _run(command, "--email", "nobody@example.org", *option)

    assert code == EXIT_NOT_FOUND
    assert "account_not_found" in _events(logs)


@pytest.mark.parametrize(
    "argv",
    [
        ["grant-role", "--email", "a@example.org", "--role", "admin"],
        ["grant-role", "--email", "a@example.org"],
        ["grant-role", "--role", "expert"],
        ["grant-specialty", "--email", "a@example.org"],
        ["revoke-specialty", "--category", "flower"],
    ],
)
def test_usage_errors_exit_with_2(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        main(argv)

    assert exited.value.code == 2


async def test_grant_specialty_is_idempotent(session: AsyncSession) -> None:
    user = await create_user(session, role=UserRole.EXPERT)
    assert user.email is not None

    first, first_logs = await _run("grant-specialty", "--email", user.email, "--category", "tree")
    again, again_logs = await _run("grant-specialty", "--email", user.email, "--category", "tree")

    assert first == again == EXIT_OK
    assert "specialty_granted" in _events(first_logs)
    assert "specialty_already_granted" in _events(again_logs)
    assert "specialty_without_expert_role" not in _events(first_logs)
    assert await _specialties(session, user) == ["tree"]
    # Specialties are not part of the auth state: no session is touched.
    assert (await user_row(session, user.id)).token_version == 0


async def test_grant_specialty_to_a_non_expert_warns(session: AsyncSession) -> None:
    user = await create_user(session)
    assert user.email is not None

    code, logs = await _run("grant-specialty", "--email", user.email, "--category", "insect")

    assert code == EXIT_OK
    assert "specialty_without_expert_role" in _events(logs)
    assert await _specialties(session, user) == ["insect"]


async def test_grant_specialty_rejects_unknown_categories(session: AsyncSession) -> None:
    user = await create_user(session, role=UserRole.EXPERT)
    assert user.email is not None

    code, logs = await _run("grant-specialty", "--email", user.email, "--category", "dragon")

    assert code == EXIT_NOT_FOUND
    assert "category_not_found" in _events(logs)
    assert await _specialties(session, user) == []


async def test_revoke_specialty_is_idempotent(session: AsyncSession) -> None:
    user = await create_user(session, role=UserRole.EXPERT, specialties=["flower", "tree"])
    assert user.email is not None

    first, first_logs = await _run("revoke-specialty", "--email", user.email, "--category", "tree")
    again, again_logs = await _run("revoke-specialty", "--email", user.email, "--category", "tree")

    assert first == again == EXIT_OK
    assert "specialty_revoked" in _events(first_logs)
    assert "specialty_not_held" in _events(again_logs)
    assert await _specialties(session, user) == ["flower"]


@pytest.mark.usefixtures("unreachable_database")
@pytest.mark.parametrize(
    "argv",
    [
        ["grant-role", "--email", "a@example.org", "--role", "expert"],
        ["grant-specialty", "--email", "a@example.org", "--category", "flower"],
        ["revoke-specialty", "--email", "a@example.org", "--category", "flower"],
    ],
)
async def test_database_errors_exit_with_1(argv: list[str]) -> None:
    code, _ = await _run(*argv)

    assert code == EXIT_FAILURE


@pytest.fixture
def unreachable_redis(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("CIRCUIF_REDIS__URL", "redis://127.0.0.1:1/0")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


async def test_a_role_change_whose_cache_invalidation_fails_exits_with_1(
    session: AsyncSession, unreachable_redis: None
) -> None:
    user = await create_user(session, specialties=["flower"])
    assert user.email is not None

    code, logs = await _run("grant-role", "--email", user.email, "--role", "expert")

    # The change is committed; the operator is told the cache was not invalidated.
    assert code == EXIT_FAILURE
    assert "auth_state_invalidation_failed" in _events(logs)
    assert (await user_row(session, user.id)).role is UserRole.EXPERT
