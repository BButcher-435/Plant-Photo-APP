"""Helpers of the feed integration tests: verified observations and their shares, follows
and posts that keep the profile counters (contract 15.13), feed requests and Redis reads
(accounts come from :func:`tests.factories.auth.create_user`)."""

from __future__ import annotations

import uuid
from typing import Any, Final

import httpx
import sqlalchemy as sa
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.core.orm import uuid7
from app.core.pagination import cursor_codec
from app.modules.auth.models import User
from app.modules.auth.service import ProfileCounterDelta, adjust_profile_counters
from app.modules.feed.consumers import FeedDeps, FeedOutcome, handle
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from app.modules.social.enums import ContentStatus, FollowStatus, PostKind
from app.modules.social.models import Post
from tests.factories import social as social_factories
from tests.factories.auth import auth_headers
from tests.factories.events import envelope, verified_event
from tests.factories.observations import create_observation

FEED_API: Final = "/api/v1/feed"
EXPLORE_API: Final = "/api/v1/feed/explore"


async def verified_observation(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    species_id: uuid.UUID,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    sensitive: bool = False,
    **values: Any,
) -> Observation:
    """A verified observation (location generalised like production does)."""
    return await create_observation(
        session,
        user_id=user_id,
        status=ObservationStatus.VERIFIED,
        species_id=species_id,
        visibility=visibility,
        is_location_sensitive=sensitive,
        **values,
    )


async def share(
    session: AsyncSession,
    deps: FeedDeps,
    *,
    user_id: uuid.UUID,
    species_id: uuid.UUID,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    **values: Any,
) -> tuple[Observation, uuid.UUID]:
    """Verify an observation and run the ``feed`` consumer on it; returns it and its post id."""
    observation = await verified_observation(
        session, user_id=user_id, species_id=species_id, visibility=visibility, **values
    )
    outcome = await handle(envelope(verified_event(observation)), deps=deps)
    assert outcome is FeedOutcome.PUBLISHED, outcome
    post_id = await share_post_id(session, observation.id)
    assert post_id is not None
    return observation, post_id


async def share_post_id(session: AsyncSession, observation_id: uuid.UUID) -> uuid.UUID | None:
    """The id of the observation's latest share post (live or deleted)."""
    found = await session.scalar(
        sa.select(Post.id)
        .where(Post.observation_id == observation_id, Post.kind == PostKind.OBSERVATION)
        .order_by(Post.created_at.desc())
        .limit(1)
    )
    return found


async def share_posts(session: AsyncSession, observation_id: uuid.UUID) -> list[Post]:
    """The observation's share posts as stored now (identity map refreshed)."""
    rows = await session.scalars(
        sa.select(Post)
        .where(Post.observation_id == observation_id, Post.kind == PostKind.OBSERVATION)
        .execution_options(populate_existing=True)
    )
    return list(rows)


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


async def members(redis: Redis, key: str) -> list[str]:
    """Timeline members, newest first."""
    return [_text(member) for member in await redis.zrevrange(key, 0, -1)]


async def post_hash(redis: Redis, key: str) -> dict[str, str]:
    raw = await redis.hgetall(key)
    return {_text(name): _text(value) for name, value in raw.items()}


async def seed_timeline(redis: Redis, key: str) -> str:
    """Make the timeline exist (one unrelated old entry); returns that member."""
    member = str(uuid7())
    await redis.zadd(key, {member: 1})
    return member


async def follow(
    session: AsyncSession,
    follower_id: uuid.UUID,
    followee_id: uuid.UUID,
    *,
    status: FollowStatus = FollowStatus.ACCEPTED,
) -> None:
    """A follow edge (no event) whose accepted state is counted on both profiles."""
    await social_factories.follow(session, follower_id, followee_id, status=status, commit=False)
    if status is FollowStatus.ACCEPTED:
        await adjust_profile_counters(
            session,
            {
                followee_id: ProfileCounterDelta(followers=1),
                follower_id: ProfileCounterDelta(following=1),
            },
        )
    await session.commit()


async def create_post(session: AsyncSession, *, author_id: uuid.UUID, **values: Any) -> Post:
    """A post (no event; :func:`tests.factories.social.create_post` arguments) counted in
    its author's ``post_count`` when it is live and published."""
    post = await social_factories.create_post(session, author_id=author_id, commit=False, **values)
    if post.deleted_at is None and post.status is ContentStatus.PUBLISHED:
        await adjust_profile_counters(session, {author_id: ProfileCounterDelta(posts=1)})
    await session.commit()
    return post


async def soft_delete_post(session: AsyncSession, post_id: uuid.UUID) -> None:
    """Delete a post in PostgreSQL only (no event: Redis still says live).

    The author's ``post_count`` follows, as the social service's deletion does.
    """
    deleted = (
        await session.execute(
            sa.update(Post)
            .where(Post.id == post_id, Post.deleted_at.is_(None))
            .values(deleted_at=sa.func.now())
            .returning(Post.author_id, Post.status)
        )
    ).one_or_none()
    if deleted is not None and deleted.status == ContentStatus.PUBLISHED:
        await adjust_profile_counters(session, {deleted.author_id: ProfileCounterDelta(posts=-1)})
    await session.commit()


async def fetch(
    client: httpx.AsyncClient,
    path: str,
    *,
    settings: Settings,
    viewer: User | None = None,
    **params: Any,
) -> httpx.Response:
    """GET a feed endpoint as ``viewer`` (anonymous when ``None``)."""
    headers = auth_headers(settings, viewer) if viewer is not None else {}
    query = {name: value for name, value in params.items() if value is not None}
    return await client.get(path, params=query, headers=headers)


def item_ids(response: httpx.Response) -> list[str]:
    """Post ids of a feed page, in order."""
    assert response.status_code == 200, response.text
    return [item["post"]["id"] for item in response.json()["items"]]


def snapshot_of(settings: Settings, cursor: str, scope: str) -> tuple[str, int]:
    """The ``(snapshot_id, offset)`` inside a feed cursor."""
    snapshot_id, offset = cursor_codec(settings.security).decode(
        cursor, scope=scope, types=(str, int)
    )
    assert isinstance(snapshot_id, str)
    assert isinstance(offset, int)
    return snapshot_id, offset
