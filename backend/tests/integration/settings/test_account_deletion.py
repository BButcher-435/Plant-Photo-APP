"""``POST /account/delete`` and the ``account`` erasure consumer (9.10, decision D48).

Transaction 1 hides the account at once; the consumer then erases its data
in ordered, batched, restartable steps under a per-user runner lock, after a
settle delay, and the hourly sweep finishes erasures whose events never
completed. Every test ends with the counter invariants (contract 15.13).
"""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import db
from app.core.enums import ContentVisibility, UserRole
from app.core.redis import redis_manager
from app.events.consumer import is_event_claimed
from app.events.events import UserDeleted
from app.events.models import OutboxEvent
from app.events.outbox import record_event
from app.events.publisher import build_envelope
from app.modules.agenda.models import JournalEntry
from app.modules.auth import service as auth_service
from app.modules.auth.enums import RefreshTokenRevokeReason, UserStatus
from app.modules.auth.models import ExpertSpecialty, RefreshToken, User, UserProfile
from app.modules.feed.timeline import TimelineStore
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from app.modules.observations.verification.pipeline import (
    HandlingResult,
    VerificationDeps,
    handle_observation_submitted,
)
from app.modules.settings import consumers, erasure
from app.modules.settings.consumers import ACCOUNT_CONSUMER, AccountDeps, ErasureOutcome
from app.modules.settings.erasure import ErasureLock, erasure_lock_key, sweep_pending_erasures
from app.modules.settings.models import UserSettings
from app.modules.social.models import Like, Post
from app.workers import account as account_tasks
from app.workers.runtime import RetryRequested
from tests.factories.auth import DEFAULT_PASSWORD, create_user
from tests.factories.events import verified_event
from tests.factories.observations import create_observation
from tests.factories.settings import set_user_settings
from tests.factories.social import create_post, like
from tests.factories.species import create_species
from tests.factories.verification import create_submission
from tests.integration.settings.helpers import API, bearer, drain, headers, login, tokens_of
from tests.invariants import assert_post_counters_consistent, assert_profile_counters_consistent

pytestmark = pytest.mark.usefixtures("counters_consistent")


def _store(settings: Settings) -> TimelineStore:
    return TimelineStore(
        redis_manager.client, key_prefix=redis_manager.key_prefix, settings=settings.feed
    )


def _deps(settings: Settings, *, budget: float | None = None) -> AccountDeps:
    return AccountDeps(
        session_factory=db.sessionmaker,
        settings=settings,
        feed_store=_store(settings),
        redis=redis_manager.client,
        budget_seconds=budget,
    )


async def _deleted_row(session: AsyncSession) -> OutboxEvent:
    row = await session.scalar(
        sa.select(OutboxEvent)
        .where(OutboxEvent.event_type == "user.deleted")
        .execution_options(populate_existing=True)
    )
    assert row is not None
    return row


async def _erased_at(session: AsyncSession, user_id: uuid.UUID) -> datetime | None:
    value: datetime | None = await session.scalar(
        sa.select(User.erased_at)
        .where(User.id == user_id)
        .execution_options(populate_existing=True)
    )
    return value


async def _delete(client: httpx.AsyncClient, settings: Settings, user: User) -> None:
    response = await client.post(
        f"{API}/account/delete",
        json={"password": DEFAULT_PASSWORD},
        headers=headers(settings, user),
    )
    assert response.status_code == 204, response.text


async def test_deletion_hides_the_account_at_once(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(
        session,
        settings=api_settings.security,
        role=UserRole.EXPERT,
        username="silinen_hesap",
        specialties=["flower"],
    )
    email = user.email
    assert email is not None
    await set_user_settings(session, user.id, theme="dark")
    tokens = await tokens_of(client, user)
    other_device = await tokens_of(client, user)
    pending = await create_submission(session, user_id=user.id, settings=api_settings)
    refused = await client.post(
        f"{API}/account/delete",
        json={"password": "Wrong-Password-2026"},
        headers=bearer(tokens["access_token"]),
    )
    assert refused.status_code == 403

    response = await client.post(
        f"{API}/account/delete",
        json={"password": DEFAULT_PASSWORD},
        headers=bearer(tokens["access_token"]),
    )

    assert response.status_code == 204
    assert response.headers["Cache-Control"] == "no-store"
    for device in (tokens, other_device):
        stale = await client.get(f"{API}/account", headers=bearer(device["access_token"]))
        assert stale.status_code == 401
        refreshed = await client.post(
            f"{API}/auth/refresh", json={"refresh_token": device["refresh_token"]}
        )
        assert refreshed.status_code == 401
    assert (await login(client, email)).json()["code"] == "invalid_credentials"
    assert (await client.get(f"{API}/users/{user.id}")).status_code == 404
    row = (
        await session.execute(
            sa.select(
                User.status,
                User.email,
                User.password_hash,
                User.role,
                User.deleted_at,
                User.erased_at,
            ).where(User.id == user.id)
        )
    ).one()
    assert row.status is UserStatus.DELETED
    assert (row.email, row.password_hash, row.erased_at) == (None, None, None)
    assert row.role is UserRole.USER
    assert row.deleted_at is not None
    for model, column in (
        (UserProfile, UserProfile.user_id),
        (UserSettings, UserSettings.user_id),
        (ExpertSpecialty, ExpertSpecialty.user_id),
    ):
        count = await session.scalar(
            sa.select(sa.func.count()).select_from(model).where(column == user.id)
        )
        assert count == 0, model.__name__
    reasons = set(
        await session.scalars(
            sa.select(RefreshToken.revoked_reason).where(RefreshToken.user_id == user.id)
        )
    )
    assert reasons == {RefreshTokenRevokeReason.ACCOUNT_DELETED}
    deleted_at = await session.scalar(
        sa.select(Observation.deleted_at).where(Observation.id == pending.observation_id)
    )
    assert deleted_at is not None
    event = await _deleted_row(session)
    assert event.payload["user_id"] == str(user.id)
    # The username and the e-mail address are free again.
    again = await client.post(
        f"{API}/auth/register",
        json={"email": email, "password": DEFAULT_PASSWORD, "username": "silinen_hesap"},
    )
    assert again.status_code == 201, again.text
    assert again.json()["user"]["id"] != str(user.id)


async def test_a_pending_observation_is_discarded_by_its_verify_task(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    submission = await create_submission(session, user_id=user.id, settings=api_settings)
    await _delete(client, api_settings, user)

    result = await handle_observation_submitted(
        submission.envelope, deps=VerificationDeps.create(api_settings)
    )

    assert result in {HandlingResult.NOT_CLAIMABLE, HandlingResult.DELETED}
    status = await session.scalar(
        sa.select(Observation.status).where(Observation.id == submission.observation_id)
    )
    assert status is ObservationStatus.PENDING
    verified = await session.scalar(
        sa.select(sa.func.count()).where(OutboxEvent.event_type == "observation.verified")
    )
    assert verified == 0


async def test_the_consumer_erases_once_and_a_second_delivery_is_a_duplicate(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    await _delete(client, api_settings, user)
    row = await _deleted_row(session)

    first = await consumers.handle(build_envelope(row), deps=_deps(api_settings))
    second = await consumers.handle(build_envelope(row), deps=_deps(api_settings))

    assert first is ErasureOutcome.ERASED
    assert second is ErasureOutcome.DUPLICATE
    assert await _erased_at(session, user.id) is not None
    assert await is_event_claimed(session, ACCOUNT_CONSUMER, row.id)


@pytest.mark.parametrize("account_overrides", [{"erasure_settle_seconds": 120}])
async def test_the_erasure_waits_for_the_settle_delay(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    await _delete(client, api_settings, user)
    row = await _deleted_row(session)

    with pytest.raises(RetryRequested) as retry:
        await consumers.handle(build_envelope(row), deps=_deps(api_settings))

    assert 100 <= retry.value.countdown <= 120
    assert await _erased_at(session, user.id) is None
    assert not await is_event_claimed(session, ACCOUNT_CONSUMER, row.id)


async def test_a_second_runner_waits_for_the_lock(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, redis: Redis
) -> None:
    user = await create_user(session, settings=api_settings.security)
    await _delete(client, api_settings, user)
    row = await _deleted_row(session)
    key = erasure_lock_key(api_settings.redis.key_prefix, user.id)
    other_runner = ErasureLock(redis_manager.client, key, ttl_seconds=60)
    assert await other_runner.acquire()

    with pytest.raises(RetryRequested) as retry:
        await consumers.handle(build_envelope(row), deps=_deps(api_settings))
    report = await sweep_pending_erasures(
        session_factory=db.sessionmaker,
        settings=api_settings,
        feed_store=_store(api_settings),
        redis=redis_manager.client,
        budget_seconds=30,
        now=datetime.now(UTC) + timedelta(hours=1),
    )

    assert retry.value.countdown == consumers.LOCK_BUSY_COUNTDOWN_SECONDS
    assert report.skipped == 1
    assert report.erased == 0
    assert await _erased_at(session, user.id) is None
    await other_runner.release()
    assert await redis.exists(key) == 0
    assert await consumers.handle(build_envelope(row), deps=_deps(api_settings)) is (
        ErasureOutcome.ERASED
    )
    assert await redis.exists(key) == 0


async def _like_posts_of(
    session: AsyncSession, liker_id: uuid.UUID, author_id: uuid.UUID, count: int
) -> list[uuid.UUID]:
    """``count`` published notes of ``author_id``, each liked by ``liker_id``, with
    consistent counters (``like_count`` 1, the author's ``post_count``)."""
    posts = [
        await create_post(session, author_id=author_id, like_count=1, commit=False)
        for _ in range(count)
    ]
    for post in posts:
        await like(session, liker_id, post.id, commit=False)
    await auth_service.adjust_profile_counters(
        session, {author_id: auth_service.ProfileCounterDelta(posts=count)}
    )
    await session.commit()
    return [post.id for post in posts]


async def _likes_of(session: AsyncSession, user_id: uuid.UUID) -> int:
    count: int | None = await session.scalar(
        sa.select(sa.func.count()).select_from(Like).where(Like.user_id == user_id)
    )
    return count or 0


async def test_a_run_cut_by_its_deadline_retries_and_completes(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    redis: Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await create_user(session, settings=api_settings.security)
    other = await create_user(session, settings=api_settings.security)
    for index in range(3):
        note = await client.post(
            f"{API}/posts",
            json={"kind": "note", "body": f"Orman yürüyüşü {'ab'[index % 2]}."},
            headers=headers(api_settings, user),
        )
        assert note.status_code == 201
    await client.put(f"{API}/users/{other.id}/follow", headers=headers(api_settings, user))
    # More likes than one erasure batch: the cut falls inside the social step.
    batch = api_settings.account.erasure_batch_size
    liked = await _like_posts_of(session, user.id, other.id, batch + 10)
    await drain(api_settings)
    await _delete(client, api_settings, user)
    row = await _deleted_row(session)
    # The erasure's clock: within the deadline for the feed and messages checks and the
    # social step's first batch, past it before the second.
    ticks: Iterator[float] = itertools.chain([0.0, 0.0, 0.0], itertools.repeat(float("inf")))
    monkeypatch.setattr(erasure, "time", SimpleNamespace(monotonic=lambda: next(ticks)))

    with pytest.raises(RetryRequested) as retry:
        await consumers.handle(build_envelope(row), deps=_deps(api_settings, budget=60))

    assert retry.value.countdown == consumers.CONTINUE_COUNTDOWN_SECONDS
    assert await _erased_at(session, user.id) is None
    assert not await is_event_claimed(session, ACCOUNT_CONSUMER, row.id)
    key = erasure_lock_key(api_settings.redis.key_prefix, user.id)
    assert await redis.exists(key) == 0
    # One committed batch of likes, its counters with it; the rest is left for the retry.
    assert await _likes_of(session, user.id) == 10
    assert await session.scalar(sa.select(sa.func.count()).where(Post.author_id == user.id)) == 3
    await assert_post_counters_consistent(session)
    await assert_profile_counters_consistent(session)
    monkeypatch.undo()

    outcome = await consumers.handle(build_envelope(row), deps=_deps(api_settings, budget=60))

    assert outcome is ErasureOutcome.ERASED
    assert await session.scalar(sa.select(sa.func.count()).where(Post.author_id == user.id)) == 0
    assert await _likes_of(session, user.id) == 0
    assert await _erased_at(session, user.id) is not None
    like_counts = set(await session.scalars(sa.select(Post.like_count).where(Post.id.in_(liked))))
    assert like_counts == {0}
    followers = await session.scalar(
        sa.select(UserProfile.follower_count).where(UserProfile.user_id == other.id)
    )
    assert followers == 0


async def test_the_sweep_finishes_an_erasure_whose_event_was_dead_lettered(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    note = await client.post(
        f"{API}/posts",
        json={"kind": "note", "body": "Göl kıyısında kuşlar."},  # noqa: RUF001 - Turkish
        headers=headers(api_settings, user),
    )
    assert note.status_code == 201
    await _delete(client, api_settings, user)
    row = await _deleted_row(session)
    recent = await sweep_pending_erasures(
        session_factory=db.sessionmaker,
        settings=api_settings,
        feed_store=_store(api_settings),
        redis=redis_manager.client,
        budget_seconds=30,
    )
    assert recent.as_dict() == {"erased": 0, "incomplete": 0, "skipped": 0}

    report = await sweep_pending_erasures(
        session_factory=db.sessionmaker,
        settings=api_settings,
        feed_store=_store(api_settings),
        redis=redis_manager.client,
        budget_seconds=30,
        now=datetime.now(UTC)
        + timedelta(minutes=api_settings.account.erasure_sweep_grace_minutes + 1),
    )

    assert report.erased == 1
    assert await _erased_at(session, user.id) is not None
    assert await session.scalar(sa.select(sa.func.count()).where(Post.author_id == user.id)) == 0
    assert not await is_event_claimed(session, ACCOUNT_CONSUMER, row.id)
    late = await consumers.handle(build_envelope(row), deps=_deps(api_settings))
    assert late is ErasureOutcome.ALREADY_ERASED
    assert await is_event_claimed(session, ACCOUNT_CONSUMER, row.id)


async def test_the_beat_sweep_task_finishes_an_erasure_whose_event_was_dead_lettered(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    """``account_erasure_sweep``'s body as the beat runs it (``sweep_run``): the process
    settings, database, Redis and timeline store, nothing replaced."""
    user = await create_user(session, settings=api_settings.security)
    other = await create_user(session, settings=api_settings.security)
    note = await client.post(
        f"{API}/posts",
        json={"kind": "note", "body": "Sazlıkta bir balıkçıl."},  # noqa: RUF001 - Turkish
        headers=headers(api_settings, user),
    )
    assert note.status_code == 201
    follow = await client.put(f"{API}/users/{other.id}/follow", headers=headers(api_settings, user))
    assert follow.status_code == 200
    await drain(api_settings)
    await _delete(client, api_settings, user)
    row = await _deleted_row(session)
    # The deletion lies beyond the sweep's grace period (its event never completed).
    grace = get_settings().account.erasure_sweep_grace_minutes
    await session.execute(
        sa.update(User)
        .where(User.id == user.id)
        .values(deleted_at=sa.func.now() - timedelta(minutes=grace + 5))
    )
    await session.commit()

    counts = await account_tasks.sweep_run(budget_seconds=30)

    assert counts == {"erased": 1, "incomplete": 0, "skipped": 0}
    assert await _erased_at(session, user.id) is not None
    assert await session.scalar(sa.select(sa.func.count()).where(Post.author_id == user.id)) == 0
    followers = await session.scalar(
        sa.select(UserProfile.follower_count).where(UserProfile.user_id == other.id)
    )
    assert followers == 0
    assert not await is_event_claimed(session, ACCOUNT_CONSUMER, row.id)
    assert await account_tasks.sweep_run(budget_seconds=30) == {
        "erased": 0,
        "incomplete": 0,
        "skipped": 0,
    }


async def test_a_live_account_is_never_erased(
    session: AsyncSession, worker_resources: Settings
) -> None:
    user = await create_user(session)
    record_event(session, UserDeleted(user_id=user.id, deleted_at=datetime.now(UTC)))
    await session.commit()
    row = await _deleted_row(session)

    outcome = await consumers.handle(build_envelope(row), deps=_deps(worker_resources))

    assert outcome is ErasureOutcome.SKIPPED
    assert await session.scalar(sa.select(User.status).where(User.id == user.id)) is (
        UserStatus.ACTIVE
    )
    assert await is_event_claimed(session, ACCOUNT_CONSUMER, row.id)


async def test_a_verification_after_the_erasure_creates_no_journal_entry_and_no_post(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    species = await create_species(session)
    late = await create_observation(
        session,
        user_id=user.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        is_location_sensitive=False,
        visibility=ContentVisibility.PUBLIC,
    )
    await _delete(client, api_settings, user)
    await drain(api_settings)
    assert await _erased_at(session, user.id) is not None

    record_event(session, verified_event(late))
    await session.commit()
    await drain(api_settings)

    journal = await session.scalar(
        sa.select(sa.func.count()).where(JournalEntry.observation_id == late.id)
    )
    posts = await session.scalar(sa.select(sa.func.count()).where(Post.observation_id == late.id))
    assert (journal, posts) == (0, 0)
