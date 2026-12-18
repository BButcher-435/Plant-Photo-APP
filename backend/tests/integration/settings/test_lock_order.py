"""Account writes concurrent with an account deletion (9.11 lock order).

Every account write locks the ``users`` row first. These tests hold one side's
transaction open in another connection (``locker``), wait until the other
side waits for a lock the locker holds (:func:`tests.locks.wait_until_blocked`
on the locker's backend pid), commit, and check that
the waiting side finishes with the documented answer instead of a deadlock
error. The erasure and the map consumer run concurrently on the same user's
observations and heatmap groups.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import create_engine, db
from app.core.enums import ContentVisibility, LocationVisibility, UserRole
from app.core.redis import redis_manager
from app.events.models import OutboxEvent
from app.events.outbox import record_event
from app.events.publisher import build_envelope
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User, UserProfile
from app.modules.feed.timeline import TimelineStore
from app.modules.map import consumers as map_consumers
from app.modules.map.models import HeatmapContribution
from app.modules.media.enums import MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from app.modules.settings import consumers
from app.modules.settings import service as settings_service
from app.modules.settings.consumers import AccountDeps, ErasureOutcome
from app.modules.settings.models import UserSettings
from tests.factories.auth import DEFAULT_PASSWORD, create_user
from tests.factories.events import deleted_event, envelope, verified_event
from tests.factories.observations import create_observation
from tests.factories.species import create_species
from tests.integration.settings.helpers import API, drain, headers, upload_avatar
from tests.locks import backend_pid, wait_until_blocked


@pytest.fixture
async def locker(api_settings: Settings) -> AsyncIterator[AsyncSession]:
    """A session on its own connection, to hold the users row while the API waits."""
    engine = create_engine(
        api_settings.database, application_name="circuif-tests-locker", null_pool=True
    )
    try:
        async with AsyncSession(engine, expire_on_commit=False, autoflush=False) as active:
            yield active
    finally:
        await engine.dispose()


async def _waits(observer: AsyncSession, task: asyncio.Task[Any], locker: AsyncSession) -> None:
    """Until ``task``'s transaction waits for a lock of ``locker``'s open transaction."""
    await wait_until_blocked(observer, task, holder_pid=await backend_pid(locker))


async def _hold_deletion(locker: AsyncSession, user: User) -> None:
    """Transaction 1 of a deletion, left open (the users row stays locked)."""
    await auth_service.lock_account(locker, user.id)
    assert await auth_service.begin_account_deletion(locker, user.id) is not None
    await settings_service.delete_user_settings(locker, user.id)


def _delete(
    client: httpx.AsyncClient, settings: Settings, user: User
) -> asyncio.Task[httpx.Response]:
    return asyncio.create_task(
        client.post(
            f"{API}/account/delete",
            json={"password": DEFAULT_PASSWORD},
            headers=headers(settings, user),
        )
    )


async def _status(session: AsyncSession, user: User) -> UserStatus:
    status: UserStatus | None = await session.scalar(
        sa.select(User.status).where(User.id == user.id).execution_options(populate_existing=True)
    )
    assert status is not None
    return status


async def test_a_settings_write_waiting_for_a_deletion_is_refused(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, locker: AsyncSession
) -> None:
    user = await create_user(session, settings=api_settings.security)
    await _hold_deletion(locker, user)

    patch = asyncio.create_task(
        client.patch(f"{API}/settings", json={"theme": "dark"}, headers=headers(api_settings, user))
    )
    await _waits(session, patch, locker)
    await locker.commit()
    response = await patch

    assert response.status_code == 401, response.text
    assert response.json()["code"] == "token_revoked"
    rows = await session.scalar(sa.select(sa.func.count()).where(UserSettings.user_id == user.id))
    assert rows == 0


async def test_a_deletion_waiting_for_a_settings_write_deletes_the_new_row(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, locker: AsyncSession
) -> None:
    user = await create_user(session, settings=api_settings.security)
    await auth_service.lock_account(locker, user.id)
    await settings_service.update_user_settings(locker, user.id, {"theme": "dark"})

    deletion = _delete(client, api_settings, user)
    await _waits(session, deletion, locker)
    await locker.commit()
    response = await deletion

    assert response.status_code == 204, response.text
    assert await _status(session, user) is UserStatus.DELETED
    rows = await session.scalar(sa.select(sa.func.count()).where(UserSettings.user_id == user.id))
    assert rows == 0


async def test_a_deletion_waiting_for_a_ban_ends_with_the_ban(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, locker: AsyncSession
) -> None:
    user = await create_user(session, settings=api_settings.security)
    moderator = await create_user(session, settings=api_settings.security, role=UserRole.MODERATOR)
    assert await auth_service.ban_account(locker, actor_id=moderator.id, user_id=user.id)

    deletion = _delete(client, api_settings, user)
    await _waits(session, deletion, locker)
    await locker.commit()
    response = await deletion

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "invalid_password"
    assert await _status(session, user) is UserStatus.BANNED
    deleted_events = await session.scalar(
        sa.select(sa.func.count()).where(OutboxEvent.event_type == "user.deleted")
    )
    assert deleted_events == 0


# The process-wide engine (``db``) runs the ban.
@pytest.mark.usefixtures("worker_resources")
async def test_a_ban_waiting_for_a_deletion_finds_no_user(
    session: AsyncSession, api_settings: Settings, locker: AsyncSession
) -> None:
    user = await create_user(session, settings=api_settings.security)
    moderator = await create_user(session, settings=api_settings.security, role=UserRole.MODERATOR)
    await _hold_deletion(locker, user)

    async def ban() -> None:
        async with db.sessionmaker() as banning:
            await auth_service.ban_account(banning, actor_id=moderator.id, user_id=user.id)
            await banning.commit()

    banned = asyncio.create_task(ban())
    await _waits(session, banned, locker)
    await locker.commit()

    with pytest.raises(auth_service.UserNotFoundError):
        await banned
    assert await _status(session, user) is UserStatus.DELETED


async def test_a_password_change_waiting_for_a_deletion_is_refused(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, locker: AsyncSession
) -> None:
    user = await create_user(session, settings=api_settings.security)
    await _hold_deletion(locker, user)

    change = asyncio.create_task(
        client.post(
            f"{API}/account/password",
            json={"current_password": DEFAULT_PASSWORD, "new_password": "Yeni-Parola-2026!"},
            headers=headers(api_settings, user),
        )
    )
    await _waits(session, change, locker)
    await locker.commit()
    response = await change

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "invalid_password"
    stored = await session.scalar(
        sa.select(User.password_hash)
        .where(User.id == user.id)
        .execution_options(populate_existing=True)
    )
    assert stored is None


async def test_an_avatar_waiting_for_a_deletion_is_refused_and_discarded(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, locker: AsyncSession
) -> None:
    user = await create_user(session, settings=api_settings.security)
    avatar = await upload_avatar(session, user.id, seed=41)
    await _hold_deletion(locker, user)

    put = asyncio.create_task(
        client.put(
            f"{API}/account/avatar",
            json={"media_id": str(avatar)},
            headers=headers(api_settings, user),
        )
    )
    await _waits(session, put, locker)
    await locker.commit()
    response = await put

    assert response.status_code == 401, response.text
    assert response.json()["code"] == "token_revoked"
    profiles = await session.scalar(
        sa.select(sa.func.count()).where(UserProfile.user_id == user.id)
    )
    assert profiles == 0
    media = (
        await session.execute(
            sa.select(MediaAsset.status, MediaAsset.attached_at)
            .where(MediaAsset.id == avatar)
            .execution_options(populate_existing=True)
        )
    ).one()
    assert media.status is MediaStatus.DELETED
    assert media.attached_at is None


async def test_the_erasure_and_the_map_consumer_run_concurrently_without_a_deadlock(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    species = await create_species(session)
    observed = datetime.now(UTC)
    observations = [
        await create_observation(
            session,
            user_id=user.id,
            status=ObservationStatus.VERIFIED,
            species_id=species.id,
            is_location_sensitive=False,
            visibility=ContentVisibility.PUBLIC,
            requested=LocationVisibility.GENERALIZED,
            observed_at=observed,
        )
        for _ in range(4)
    ]
    retained, purged = observations[:2], observations[2:]
    for observation in observations:
        record_event(session, verified_event(observation))
    await session.commit()
    await drain(api_settings)
    # Deleted later; their deletion events are delivered concurrently with the erasure.
    await session.execute(
        sa.update(Observation)
        .where(Observation.id.in_([observation.id for observation in purged]))
        .values(deleted_at=datetime.now(UTC))
    )
    await session.commit()
    response = await client.post(
        f"{API}/account/delete",
        json={"password": DEFAULT_PASSWORD},
        headers=headers(api_settings, user),
    )
    assert response.status_code == 204
    deleted_row = await session.scalar(
        sa.select(OutboxEvent).where(OutboxEvent.event_type == "user.deleted")
    )
    assert deleted_row is not None

    account_deps = AccountDeps(
        session_factory=db.sessionmaker,
        settings=api_settings,
        feed_store=TimelineStore(
            redis_manager.client, key_prefix=redis_manager.key_prefix, settings=api_settings.feed
        ),
        redis=redis_manager.client,
        budget_seconds=None,
    )
    map_deps = map_consumers.MapDeps(db.sessionmaker, api_settings)
    results = await asyncio.gather(
        consumers.handle(build_envelope(deleted_row), deps=account_deps),
        *(
            map_consumers.handle(envelope(verified_event(observation)), deps=map_deps)
            for observation in retained
        ),
        *(
            map_consumers.handle(envelope(deleted_event(observation)), deps=map_deps)
            for observation in purged
        ),
    )

    assert results[0] is ErasureOutcome.ERASED
    contributions = set(await session.scalars(sa.select(HeatmapContribution.observation_id)))
    assert contributions == {observation.id for observation in retained}
    remaining = set(
        await session.scalars(sa.select(Observation.id).where(Observation.user_id == user.id))
    )
    assert remaining == {observation.id for observation in retained}
