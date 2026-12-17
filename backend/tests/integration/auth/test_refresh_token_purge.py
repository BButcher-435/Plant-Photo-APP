"""Daily purge of long-expired refresh tokens (``circuif.maintenance.purge_refresh_tokens``)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.db import create_engine, create_sessionmaker
from app.core.orm import uuid7
from app.modules.auth.enums import RefreshTokenRevokeReason
from app.modules.auth.models import RefreshToken, User
from app.modules.auth.service import purge_expired_refresh_tokens
from app.workers.maintenance import purge_refresh_tokens
from tests.factories.auth import create_user


@pytest.fixture
async def session_factory(
    settings: Settings, clean_database: None
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_engine(settings.database, application_name="circuif-tests", null_pool=True)
    try:
        yield create_sessionmaker(engine)
    finally:
        await engine.dispose()


async def _token(
    session: AsyncSession,
    user: User,
    *,
    expired_days_ago: float,
    revoked: bool = False,
    replaced_by: uuid.UUID | None = None,
) -> uuid.UUID:
    """A token row that expired ``expired_days_ago`` days ago (negative: in the future)."""
    token_id = uuid7()
    expires = sa.func.now() - timedelta(days=expired_days_ago)
    session.add(
        RefreshToken(
            id=token_id,
            user_id=user.id,
            family_id=user.id,
            token_hash=uuid.uuid4().hex * 2,
            issued_at=expires - timedelta(days=30),
            expires_at=expires,
            revoked_at=sa.func.now() if revoked else None,
            revoked_reason=RefreshTokenRevokeReason.ROTATED if revoked else None,
            replaced_by_id=replaced_by,
        )
    )
    await session.flush()
    return token_id


async def _remaining(session: AsyncSession) -> dict[uuid.UUID, uuid.UUID | None]:
    rows = await session.execute(sa.select(RefreshToken.id, RefreshToken.replaced_by_id))
    remaining = {row.id: row.replaced_by_id for row in rows}
    await session.commit()
    return remaining


async def test_only_tokens_expired_for_over_thirty_days_are_deleted(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    user = await create_user(session)
    live = await _token(session, user, expired_days_ago=-20)
    recent = await _token(session, user, expired_days_ago=29, revoked=True)
    # An old rotated token whose successor is kept, and a kept token whose
    # successor is deleted (its reference is cleared, ON DELETE SET NULL).
    old_rotated = await _token(session, user, expired_days_ago=45, revoked=True, replaced_by=live)
    old_successor = await _token(session, user, expired_days_ago=31)
    keeps_reference = await _token(
        session, user, expired_days_ago=10, revoked=True, replaced_by=old_successor
    )
    old_unrevoked = await _token(session, user, expired_days_ago=400)
    await session.commit()

    deleted = await purge_expired_refresh_tokens(session_factory, batch_size=2)

    assert deleted == 3
    remaining = await _remaining(session)
    assert set(remaining) == {live, recent, keeps_reference}
    assert remaining[keeps_reference] is None
    assert old_rotated not in remaining
    assert old_unrevoked not in remaining


async def test_the_purge_is_bounded_per_run(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    user = await create_user(session)
    for days in (31, 32, 33):
        await _token(session, user, expired_days_ago=days)
    await session.commit()

    first = await purge_expired_refresh_tokens(session_factory, batch_size=1, max_batches=2)
    second = await purge_expired_refresh_tokens(session_factory, batch_size=1, max_batches=2)
    third = await purge_expired_refresh_tokens(session_factory, batch_size=1, max_batches=2)

    assert (first, second, third) == (2, 1, 0)
    assert await _remaining(session) == {}


async def test_the_task_handler_purges_through_the_worker_database(
    session: AsyncSession, worker_resources: Settings
) -> None:
    user = await create_user(session)
    kept = await _token(session, user, expired_days_ago=1)
    await _token(session, user, expired_days_ago=31, revoked=True)
    await session.commit()

    assert await purge_refresh_tokens() == 1
    assert set(await _remaining(session)) == {kept}
