"""Account erasure completeness across every module (9.10.2 and 9.10.3, decision D49).

A user with data in every module deletes the account; after the ``account``
consumer ran (settle delay 0) and the media garbage collection purged the
discarded objects, nothing of the user is left except the tombstone ``users``
row, the anonymised verified public observation (with its derivatives and
heatmap contribution) and the documented id-only references (actor and audit
columns, moderation reports, the counterpart's side of the conversation,
media rows without content).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import sqlalchemy as sa
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.storage import Bucket, KeySpace
from app.events.outbox import record_event
from app.model_registry import metadata
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.contests.enums import ContestStatus
from app.modules.contests.models import ContestParticipant
from app.modules.map.models import HeatmapContribution
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.media.service import purge_discarded_media
from app.modules.messages.models import DirectMessage
from app.modules.notifications.models import Notification
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from app.modules.social.enums import ReportTargetType
from app.modules.social.models import Comment, ModerationReport, Post
from tests.factories.auth import DEFAULT_PASSWORD, create_user
from tests.factories.contests import add_participant, create_contest
from tests.factories.events import verified_event
from tests.factories.media import create_processed_media, create_uploaded_media
from tests.factories.observations import create_observation
from tests.factories.settings import create_ticket, set_user_settings
from tests.factories.social import create_report
from tests.factories.species import create_species
from tests.factories.verification import create_submission
from tests.integration.settings.helpers import API, bucket_keys, drain, headers, upload_avatar
from tests.invariants import assert_post_counters_consistent, assert_profile_counters_consistent
from tests.privacy import assert_no_personal_data

NOTE = "Çam ormanında sabah yürüyüşü."  # noqa: RUF001 - Turkish dotless i
REPLY = "Ben de oradaydım, çok güzeldi."  # noqa: RUF001 - Turkish dotless i
USERNAME = "kaybolacak_hesap"
DISPLAY_NAME = "Silinecek Kişi"


@dataclass(frozen=True, slots=True)
class Erased:
    user: User
    counterpart: User
    email: str
    retained_id: uuid.UUID
    retained_media_id: uuid.UUID
    counterpart_post_id: uuid.UUID
    final_contest_id: uuid.UUID
    report_id: uuid.UUID
    media_ids: frozenset[uuid.UUID]


@dataclass(frozen=True, slots=True)
class Observed:
    retained: Observation
    retained_media_id: uuid.UUID
    followers_only: Observation
    purged_public: Observation
    pending_media_id: uuid.UUID


async def _ok(response: Awaitable[httpx.Response], status: int = 200) -> dict[str, Any]:
    answer = await response
    assert answer.status_code == status, answer.text
    return answer.json() if answer.content else {}


async def _observations(
    session: AsyncSession, settings: Settings, user: User, species_id: int
) -> Observed:
    """Retained, followers-only, rejected, deleted-but-counted and pending observations."""
    observed_at = datetime.now(UTC) - timedelta(days=2)
    retained_media = await create_processed_media(
        session, owner_id=user.id, seed=22, visibility=ContentVisibility.PUBLIC
    )
    retained = await create_observation(
        session,
        user_id=user.id,
        media_id=retained_media.media_id,
        status=ObservationStatus.VERIFIED,
        species_id=species_id,
        is_location_sensitive=False,
        requested=LocationVisibility.GENERALIZED,
        observed_at=observed_at,
        note="Kayalıkların arkasında gördüm.",  # noqa: RUF001 - Turkish dotless i
    )
    await session.execute(
        sa.update(Observation)
        .where(Observation.id == retained.id)
        .values(last_verification_error="TimeoutError: classifier unreachable")
    )
    followers_media = await create_processed_media(session, owner_id=user.id, seed=23)
    followers_only = await create_observation(
        session,
        user_id=user.id,
        media_id=followers_media.media_id,
        status=ObservationStatus.VERIFIED,
        species_id=species_id,
        is_location_sensitive=False,
        visibility=ContentVisibility.FOLLOWERS,
        observed_at=observed_at,
    )
    await create_observation(session, user_id=user.id, status=ObservationStatus.REJECTED)
    purged_media = await create_processed_media(
        session, owner_id=user.id, seed=24, visibility=ContentVisibility.PUBLIC
    )
    purged_public = await create_observation(
        session,
        user_id=user.id,
        media_id=purged_media.media_id,
        status=ObservationStatus.VERIFIED,
        species_id=species_id,
        is_location_sensitive=False,
        requested=LocationVisibility.GENERALIZED,
        observed_at=observed_at - timedelta(hours=3),
    )
    pending = await create_submission(session, user_id=user.id, seed=25, settings=settings)
    return Observed(
        retained=retained,
        retained_media_id=retained_media.media_id,
        followers_only=followers_only,
        purged_public=purged_public,
        pending_media_id=pending.media_id,
    )


async def _contests(
    session: AsyncSession, settings: Settings, user: User, counterpart: User, observed: Observed
) -> uuid.UUID:
    """An open contest fed by the verified events and a finalised one; its id."""
    open_contest = await create_contest(session)
    for participant in (user, counterpart):
        await add_participant(session, contest_id=open_contest.id, user_id=participant.id)
    final_contest = await create_contest(
        session, status=ContestStatus.FINISHED, finalized_at=datetime.now(UTC)
    )
    await add_participant(
        session,
        contest_id=final_contest.id,
        user_id=user.id,
        score=3.0,
        final_rank=1,
        is_winner=True,
    )
    await add_participant(
        session, contest_id=final_contest.id, user_id=counterpart.id, score=1.0, final_rank=2
    )
    for observation in (observed.retained, observed.followers_only, observed.purged_public):
        record_event(session, verified_event(observation))
    await session.commit()
    await drain(settings)
    # Deleted later, its deletion event never processed: its contribution stays.
    await session.execute(
        sa.update(Observation)
        .where(Observation.id == observed.purged_public.id)
        .values(deleted_at=datetime.now(UTC))
    )
    await session.commit()
    return final_contest.id


async def _social(
    client: httpx.AsyncClient,
    me: dict[str, str],
    other: dict[str, str],
    ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID, int],
) -> uuid.UUID:
    """Posts, likes, bookmarks, comments with a reply, follows and a block; the other post."""
    user_id, counterpart_id, third_id, species_id = ids
    own_post = await _ok(
        client.post(f"{API}/posts", json={"kind": "note", "body": NOTE}, headers=me), 201
    )
    other_post = await _ok(
        client.post(f"{API}/posts", json={"kind": "note", "body": REPLY}, headers=other), 201
    )
    own_post_id, other_post_id = own_post["post"]["id"], other_post["post"]["id"]
    await _ok(client.put(f"{API}/posts/{own_post_id}/like", headers=other))
    await _ok(client.put(f"{API}/posts/{own_post_id}/bookmark", headers=other))
    await _ok(
        client.post(f"{API}/posts/{own_post_id}/comments", json={"body": REPLY}, headers=other), 201
    )
    await _ok(client.put(f"{API}/posts/{other_post_id}/like", headers=me))
    await _ok(client.put(f"{API}/posts/{other_post_id}/bookmark", headers=me))
    await _ok(client.put(f"{API}/species/{species_id}/bookmark", headers=me))
    comment = await _ok(
        client.post(f"{API}/posts/{other_post_id}/comments", json={"body": NOTE}, headers=me), 201
    )
    await _ok(
        client.post(
            f"{API}/posts/{other_post_id}/comments",
            json={"body": REPLY, "parent_id": comment["id"]},
            headers=other,
        ),
        201,
    )
    await _ok(
        client.post(f"{API}/posts/{other_post_id}/comments", json={"body": REPLY}, headers=me), 201
    )
    await _ok(client.put(f"{API}/users/{counterpart_id}/follow", headers=me))
    await _ok(client.put(f"{API}/users/{user_id}/follow", headers=other))
    response = await client.put(f"{API}/users/{third_id}/block", headers=me)
    assert response.status_code == 204
    return uuid.UUID(other_post_id)


async def _messages(
    client: httpx.AsyncClient,
    session: AsyncSession,
    user: User,
    counterpart: User,
    *,
    me: dict[str, str],
    other: dict[str, str],
) -> None:
    """Messages both ways, a photo among them."""
    conversation = await _ok(
        client.post(
            f"{API}/messages/conversations", json={"user_id": str(counterpart.id)}, headers=me
        ),
        201,
    )
    messages = f"{API}/messages/conversations/{conversation['id']}/messages"
    photo = await create_uploaded_media(session, owner_id=user.id, purpose=MediaPurpose.MESSAGE)
    for body, author in (
        ({"kind": "text", "body": NOTE}, me),
        ({"kind": "image", "media_id": str(photo)}, me),
        ({"kind": "text", "body": REPLY}, other),
    ):
        await _ok(
            client.post(
                messages, json={"client_message_id": str(uuid.uuid4()), **body}, headers=author
            ),
            201,
        )


async def _build(client: httpx.AsyncClient, session: AsyncSession, settings: Settings) -> Erased:
    user = await create_user(
        session,
        settings=settings.security,
        username=USERNAME,
        display_name=DISPLAY_NAME,
        bio="Bu biyografi silinecek.",
    )
    counterpart = await create_user(session, settings=settings.security)
    third = await create_user(session, settings=settings.security)
    assert user.email is not None
    me, other = headers(settings, user), headers(settings, counterpart)
    await set_user_settings(session, user.id, theme="dark")
    await set_user_settings(session, counterpart.id, messages_from="everyone")
    species = await create_species(session)

    # Profile: avatar (public derivatives) and a login session.
    avatar = await upload_avatar(session, user.id, seed=21)
    await _ok(client.put(f"{API}/account/avatar", json={"media_id": str(avatar)}, headers=me))
    await _ok(
        client.post(f"{API}/auth/login", json={"email": user.email, "password": DEFAULT_PASSWORD})
    )

    observed = await _observations(session, settings, user, species.id)
    final_contest_id = await _contests(session, settings, user, counterpart, observed)
    counterpart_post_id = await _social(
        client, me, other, (user.id, counterpart.id, third.id, species.id)
    )
    await _messages(client, session, user, counterpart, me=me, other=other)

    # Feed keys of the user, a ticket and a report.
    await _ok(client.get(f"{API}/feed", headers=me))
    await create_ticket(session, user_id=user.id)
    report = await create_report(
        session,
        target_type=ReportTargetType.POST,
        target_id=counterpart_post_id,
        reporter_id=user.id,
        target_owner_id=counterpart.id,
    )
    await drain(settings)
    media_ids = frozenset(
        await session.scalars(sa.select(MediaAsset.id).where(MediaAsset.owner_id == user.id))
    )
    assert observed.pending_media_id in media_ids
    return Erased(
        user=user,
        counterpart=counterpart,
        email=user.email,
        retained_id=observed.retained.id,
        retained_media_id=observed.retained_media_id,
        counterpart_post_id=counterpart_post_id,
        final_contest_id=final_contest_id,
        report_id=report.id,
        media_ids=media_ids,
    )


async def _references(session: AsyncSession, user_id: uuid.UUID) -> dict[str, int]:
    """Rows of every table whose foreign key to ``users`` names ``user_id``."""
    found: dict[str, int] = {}
    for table in metadata.sorted_tables:
        for column in table.columns:
            if not any(key.column.table.name == "users" for key in column.foreign_keys):
                continue
            count = await session.scalar(
                sa.select(sa.func.count()).select_from(table).where(column == user_id)
            )
            if count:
                found[f"{table.name}.{column.name}"] = int(count)
    return found


async def _assert_tombstone(session: AsyncSession, world: Erased) -> None:
    """The tombstone row and only the documented id-only references are left."""
    user_id = world.user.id
    tombstone = (await session.execute(sa.select(User).where(User.id == user_id))).scalar_one()
    await session.refresh(tombstone)
    assert tombstone.status is UserStatus.DELETED
    assert tombstone.erased_at is not None
    assert (tombstone.email, tombstone.password_hash) == (None, None)

    references = await _references(session, user_id)
    assert set(references) <= {
        "observations.user_id",
        "media_assets.owner_id",
        "direct_messages.sender_id",
        "dm_conversations.user_low_id",
        "dm_conversations.user_high_id",
        "comments.author_id",
        "moderation_reports.reporter_id",
        "notifications.actor_id",
    }, references
    assert references["observations.user_id"] == 1


async def _assert_retained(session: AsyncSession, world: Erased) -> None:
    """The retained observation: anonymised, public derivatives kept, original gone."""
    retained = (
        await session.execute(
            sa.select(
                Observation.note, Observation.last_verification_error, Observation.status
            ).where(Observation.id == world.retained_id)
        )
    ).one()
    assert (retained.note, retained.last_verification_error) == (None, None)
    assert retained.status is ObservationStatus.VERIFIED
    retained_asset = (
        await session.execute(
            sa.select(MediaAsset.status, MediaAsset.original_purged_at).where(
                MediaAsset.id == world.retained_media_id
            )
        )
    ).one()
    assert retained_asset.status is MediaStatus.PROCESSED
    assert retained_asset.original_purged_at is not None
    contributions = set(await session.scalars(sa.select(HeatmapContribution.observation_id)))
    assert contributions == {world.retained_id}


async def _assert_media(session: AsyncSession, world: Erased) -> None:
    """Every other media of the user: a row without content and no object anywhere."""
    for media_id in world.media_ids - {world.retained_media_id}:
        asset = (
            await session.execute(
                sa.select(MediaAsset.status, MediaAsset.objects_purged_at, MediaAsset.sha256).where(
                    MediaAsset.id == media_id
                )
            )
        ).one()
        assert asset.status is MediaStatus.DELETED, media_id
        assert asset.objects_purged_at is not None
        assert asset.sha256 is None
    stored = {key for bucket in Bucket for key in await bucket_keys(bucket)}
    for media_id in world.media_ids:
        keys = {key for key in stored if str(media_id) in key}
        if media_id == world.retained_media_id:
            assert keys
            assert all(key.startswith(f"{KeySpace.DERIVED}/") for key in keys)
        else:
            assert keys == set(), media_id


async def _assert_id_only_references(session: AsyncSession, world: Erased) -> None:
    """The documented id-only references hold no content."""
    user_id = world.user.id
    wiped = (
        await session.execute(
            sa.select(DirectMessage.body, DirectMessage.media_id, DirectMessage.deleted_at).where(
                DirectMessage.sender_id == user_id
            )
        )
    ).all()
    assert wiped
    assert all(row.body is None and row.media_id is None and row.deleted_at for row in wiped)
    comments = (
        await session.execute(
            sa.select(Comment.body, Comment.deleted_at).where(Comment.author_id == user_id)
        )
    ).all()
    assert all(row.body == "" and row.deleted_at is not None for row in comments)
    assert (
        await session.scalar(
            sa.select(ModerationReport.reporter_id).where(ModerationReport.id == world.report_id)
        )
        == user_id
    )
    actor_rows = list(
        await session.scalars(
            sa.select(Notification.user_id).where(Notification.actor_id == user_id)
        )
    )
    assert set(actor_rows) == {world.counterpart.id}


async def _assert_counterpart_side(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings, world: Erased
) -> None:
    """The counterpart keeps their side; the finalised contest keeps their rank."""
    counterpart_messages = await session.scalar(
        sa.select(sa.func.count()).where(DirectMessage.sender_id == world.counterpart.id)
    )
    assert counterpart_messages == 1
    assert (
        await session.scalar(
            sa.select(ContestParticipant.final_rank).where(
                ContestParticipant.contest_id == world.final_contest_id,
                ContestParticipant.user_id == world.counterpart.id,
            )
        )
        == 2
    )
    conversations = await client.get(
        f"{API}/messages/conversations", headers=headers(settings, world.counterpart)
    )
    (conversation,) = conversations.json()["items"]
    assert conversation["counterpart"] is None
    await assert_profile_counters_consistent(session)
    await assert_post_counters_consistent(session)
    remaining_post = await session.scalar(
        sa.select(Post.like_count).where(Post.id == world.counterpart_post_id)
    )
    assert remaining_post == 0


async def _assert_nothing_public(
    client: httpx.AsyncClient, redis: Redis, settings: Settings, world: Erased
) -> None:
    """No feed key and no personal data in Redis; public responses no longer name the user."""
    user_id = world.user.id
    prefix = settings.redis.key_prefix
    for kind in ("home", "author", "celeb"):
        assert await redis.exists(f"{prefix}:feed:{kind}:{user_id}") == 0
    values: list[str] = []
    async for key in redis.scan_iter(match=f"{prefix}:*"):
        if await redis.type(key) == b"hash":
            values.extend(value.decode() for value in (await redis.hgetall(key)).values())
    assert_no_personal_data(values, emails=[world.email], strings=[USERNAME, DISPLAY_NAME])

    explore = await client.get(f"{API}/feed/explore")
    assert_no_personal_data(explore.json(), emails=[world.email], strings=[USERNAME])
    detail = await client.get(f"{API}/observations/{world.retained_id}")
    assert detail.status_code == 200
    assert detail.json()["user"] is None
    assert detail.json()["note"] is None
    assert str(user_id) not in detail.text


async def test_nothing_of_the_user_is_left_but_the_retained_observation(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    redis: Redis,
) -> None:
    world = await _build(client, session, api_settings)
    heatmap_before = await session.scalar(
        sa.select(sa.func.count()).select_from(HeatmapContribution)
    )
    assert heatmap_before == 2

    deleted = await client.post(
        f"{API}/account/delete",
        json={"password": DEFAULT_PASSWORD},
        headers=headers(api_settings, world.user),
    )
    assert deleted.status_code == 204
    await drain(api_settings)
    await purge_discarded_media(db.sessionmaker, batch_size=1000)

    await _assert_tombstone(session, world)
    await _assert_retained(session, world)
    await _assert_media(session, world)
    await _assert_id_only_references(session, world)
    await _assert_counterpart_side(client, session, api_settings, world)
    await _assert_nothing_public(client, redis, api_settings, world)
