"""The social service layer: observation share posts, feed reads, the follow
graph, blocks, viewer state and profile privacy."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility
from app.modules.auth.enums import UserStatus
from app.modules.observations.enums import ObservationStatus
from app.modules.settings.enums import ProfileVisibility
from app.modules.social import service
from app.modules.social.enums import FollowStatus, PostKind
from app.modules.social.models import Post
from tests.factories.auth import create_user
from tests.factories.feed import bulk_observation_posts, create_observation_post
from tests.factories.observations import create_observation
from tests.factories.settings import set_user_settings
from tests.factories.social import block, bookmark, create_post, follow, like
from tests.factories.species import create_species
from tests.locks import backend_pid, wait_until_blocked


async def _user(session: AsyncSession, **values: Any) -> uuid.UUID:
    return (await create_user(session, **values)).id


async def _verified_observation(session: AsyncSession, user_id: uuid.UUID) -> uuid.UUID:
    species = await create_species(session)
    observation = await create_observation(
        session, user_id=user_id, status=ObservationStatus.VERIFIED, species_id=species.id
    )
    return observation.id


async def _post_count(session: AsyncSession, observation_id: uuid.UUID) -> tuple[int, int]:
    """(live, deleted) share posts of the observation."""
    rows = (
        await session.execute(
            sa.select(Post.deleted_at.is_(None), sa.func.count())
            .where(Post.observation_id == observation_id)
            .group_by(Post.deleted_at.is_(None))
        )
    ).all()
    await session.commit()
    counts = {bool(live): int(count) for live, count in rows}
    return counts.get(True, 0), counts.get(False, 0)


@contextmanager
def captured_sql(session: AsyncSession) -> Iterator[list[str]]:
    statements: list[str] = []
    engine = session.bind.sync_engine  # type: ignore[union-attr]

    def record(*args: Any) -> None:
        statements.append(str(args[2]))

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


# --- Observation share posts ----------------------------------------------------

# Contract 15.13: the share-post writes keep the profile and post counters exact. The
# read tests below arrange rows with the plain factories (counters untouched) instead.
counted = pytest.mark.usefixtures("counters_consistent")


@counted
async def test_the_share_post_is_inserted_once(session: AsyncSession) -> None:
    author = await _user(session)
    observation_id = await _verified_observation(session, author)

    first = await service.ensure_observation_post(
        session,
        observation_id=observation_id,
        author_id=author,
        visibility=ContentVisibility.PUBLIC,
    )
    await session.commit()
    again = await service.ensure_observation_post(
        session,
        observation_id=observation_id,
        author_id=author,
        visibility=ContentVisibility.FOLLOWERS,
    )
    await session.commit()

    assert first is not None
    assert first.created is True
    assert again == service.PostRef(post_id=first.post_id, created=False)
    post = (await service.get_posts(session, [first.post_id]))[first.post_id]
    assert post.kind is PostKind.OBSERVATION
    assert post.author_id == author
    assert post.observation_id == observation_id
    assert post.visibility is ContentVisibility.PUBLIC
    assert post.body is None
    assert (post.like_count, post.comment_count, post.bookmark_count) == (0, 0, 0)
    assert post.is_feed_eligible is True
    assert post.is_deleted is False
    assert await _post_count(session, observation_id) == (1, 0)


@pytest.mark.parametrize("visibility", [ContentVisibility.PRIVATE, "private"])
async def test_private_observations_are_never_shared(
    session: AsyncSession, visibility: ContentVisibility
) -> None:
    with pytest.raises(ValueError, match="public and followers-only"):
        await service.ensure_observation_post(
            session, observation_id=uuid.uuid4(), author_id=uuid.uuid4(), visibility=visibility
        )


@counted
async def test_a_removed_share_is_never_revived_and_removal_is_repeatable(
    session: AsyncSession,
) -> None:
    author = await _user(session)
    observation_id = await _verified_observation(session, author)
    created = await service.ensure_observation_post(
        session,
        observation_id=observation_id,
        author_id=author,
        visibility=ContentVisibility.FOLLOWERS,
    )
    await session.commit()
    assert created is not None

    removed = await service.remove_observation_post(session, observation_id)
    await session.commit()
    removed_again = await service.remove_observation_post(session, observation_id)
    await session.commit()
    revived = await service.ensure_observation_post(
        session,
        observation_id=observation_id,
        author_id=author,
        visibility=ContentVisibility.PUBLIC,
    )
    await session.commit()

    assert removed is not None
    assert removed.id == created.post_id
    assert removed.is_deleted is True
    assert removed.author_id == author
    assert removed.visibility is ContentVisibility.FOLLOWERS
    # A retried delete still learns which post it was.
    assert removed_again == removed
    assert revived is None
    assert await _post_count(session, observation_id) == (0, 1)
    assert await service.remove_observation_post(session, uuid.uuid4()) is None


@counted
async def test_concurrent_inserts_return_the_winner(session: AsyncSession) -> None:
    author = await _user(session)
    observation_id = await _verified_observation(session, author)
    engine = session.bind

    async with AsyncSession(engine) as first, AsyncSession(engine) as second:
        await first.begin()
        winner = await service.ensure_observation_post(
            first,
            observation_id=observation_id,
            author_id=author,
            visibility=ContentVisibility.PUBLIC,
        )

        async def contender() -> service.PostRef | None:
            async with second.begin():
                return await service.ensure_observation_post(
                    second,
                    observation_id=observation_id,
                    author_id=author,
                    visibility=ContentVisibility.PUBLIC,
                )

        waiting = asyncio.create_task(contender())
        # Blocked on the unique index until the first transaction ends.
        await wait_until_blocked(session, waiting, holder_pid=await backend_pid(first))
        await first.commit()
        loser = await asyncio.wait_for(waiting, timeout=10)

    assert winner is not None
    assert winner.created is True
    assert loser == service.PostRef(post_id=winner.post_id, created=False)
    assert await _post_count(session, observation_id) == (1, 0)


@counted
async def test_a_rolled_back_insert_lets_the_contender_insert(session: AsyncSession) -> None:
    author = await _user(session)
    observation_id = await _verified_observation(session, author)
    engine = session.bind

    async with AsyncSession(engine) as first, AsyncSession(engine) as second:
        await first.begin()
        abandoned = await service.ensure_observation_post(
            first,
            observation_id=observation_id,
            author_id=author,
            visibility=ContentVisibility.PUBLIC,
        )

        async def contender() -> service.PostRef | None:
            async with second.begin():
                return await service.ensure_observation_post(
                    second,
                    observation_id=observation_id,
                    author_id=author,
                    visibility=ContentVisibility.PUBLIC,
                )

        waiting = asyncio.create_task(contender())
        await wait_until_blocked(session, waiting, holder_pid=await backend_pid(first))
        await first.rollback()
        inserted = await asyncio.wait_for(waiting, timeout=10)

    assert abandoned is not None
    assert inserted is not None
    assert inserted.created is True
    assert inserted.post_id != abandoned.post_id
    assert await _post_count(session, observation_id) == (1, 0)


# --- Feed reads -----------------------------------------------------------------------


async def test_get_posts_includes_deleted_posts(session: AsyncSession) -> None:
    author = await _user(session)
    species = await create_species(session)
    shared = await create_observation_post(session, author_id=author, species_id=species.id)
    note = await create_post(session, author_id=author, deleted=True, like_count=3)

    posts = await service.get_posts(session, [shared.post_id, note.id, uuid.uuid4()])

    assert set(posts) == {shared.post_id, note.id}
    assert posts[shared.post_id].observation_id == shared.observation_id
    assert posts[note.id].is_deleted is True
    assert posts[note.id].kind is PostKind.NOTE
    assert posts[note.id].like_count == 3
    assert await service.get_posts(session, []) == {}


async def test_recent_posts_of_authors_merge_newest_first(session: AsyncSession) -> None:
    authors = [await _user(session) for _ in range(3)]
    stranger = await _user(session)
    species = await create_species(session)
    now = datetime.now(UTC)
    seeded = await bulk_observation_posts(
        session,
        author_ids=authors,
        species_ids=[species.id],
        posts_per_author=4,
        newest=now,
        spacing=timedelta(minutes=10),
    )
    await bulk_observation_posts(
        session, author_ids=[stranger], species_ids=[species.id], posts_per_author=2, newest=now
    )
    since = now - timedelta(days=1)
    hidden = [
        await create_post(session, author_id=authors[0], deleted=True),
        await create_post(session, author_id=authors[0], is_feed_eligible=False),
        await create_post(session, author_id=authors[0], visibility=ContentVisibility.PRIVATE),
        await create_post(session, author_id=authors[0], created_at=since - timedelta(hours=1)),
    ]
    followers_only = await create_post(
        session,
        author_id=authors[1],
        visibility=ContentVisibility.FOLLOWERS,
        created_at=now - timedelta(minutes=5),
    )

    posts = await service.recent_posts_of_authors(session, authors, since=since, limit=50)
    top = await service.recent_posts_of_authors(session, authors, since=since, limit=3)

    expected = sorted(
        [(post.created_at, post.post_id) for post in seeded]
        + [(followers_only.created_at, followers_only.id)],
        reverse=True,
    )
    assert [post.id for post in posts] == [post_id for _, post_id in expected]
    assert not {post.id for post in posts} & {post.id for post in hidden}
    assert {post.author_id for post in posts} == set(authors)
    assert [post.id for post in top] == [post_id for _, post_id in expected[:3]]
    assert await service.recent_posts_of_authors(session, [], since=since, limit=5) == []
    assert await service.recent_posts_of_authors(session, authors, since=since, limit=0) == []


async def test_recent_public_posts_only_live_public_and_feed_eligible(
    session: AsyncSession,
) -> None:
    author = await _user(session)
    now = datetime.now(UTC)
    newer = await create_post(session, author_id=author, created_at=now - timedelta(minutes=1))
    older = await create_post(session, author_id=author, created_at=now - timedelta(minutes=2))
    excluded = [
        await create_post(session, author_id=author, visibility=ContentVisibility.FOLLOWERS),
        await create_post(session, author_id=author, deleted=True),
        await create_post(session, author_id=author, is_feed_eligible=False),
        await create_post(session, author_id=author, created_at=now - timedelta(days=40)),
    ]

    posts = await service.recent_public_posts(session, since=now - timedelta(days=30), limit=10)
    limited = await service.recent_public_posts(session, since=now - timedelta(days=30), limit=1)

    assert [post.id for post in posts] == [newer.id, older.id]
    assert not {post.id for post in posts} & {post.id for post in excluded}
    assert [post.id for post in limited] == [newer.id]
    assert await service.recent_public_posts(session, since=now, limit=0) == []


# --- Follow graph ---------------------------------------------------------------------


async def test_accepted_followers_are_iterated_in_keyset_batches(session: AsyncSession) -> None:
    author = await _user(session)
    other_author = await _user(session)
    followers = sorted([await _user(session) for _ in range(7)])
    pending = [await _user(session) for _ in range(2)]
    for follower in followers:
        await follow(session, follower, author)
    for requester in pending:
        await follow(session, requester, author, status=FollowStatus.PENDING)
    await follow(session, followers[0], other_author)

    batches = [
        batch async for batch in service.iter_accepted_follower_ids(session, author, batch_size=3)
    ]
    exact = [
        batch async for batch in service.iter_accepted_follower_ids(session, author, batch_size=7)
    ]
    nobody = [
        batch
        async for batch in service.iter_accepted_follower_ids(session, uuid.uuid4(), batch_size=3)
    ]

    assert batches == [followers[:3], followers[3:6], followers[6:]]
    assert exact == [followers]
    assert nobody == []
    with pytest.raises(ValueError, match="batch_size"):
        async for _ in service.iter_accepted_follower_ids(session, author, batch_size=0):
            pass


async def test_followees_mutuals_and_follower_checks_count_accepted_follows_only(
    session: AsyncSession,
) -> None:
    me, friend, idol, requested, fan = [await _user(session) for _ in range(5)]
    await follow(session, me, friend)
    await follow(session, friend, me)
    await follow(session, me, idol)
    await follow(session, me, requested, status=FollowStatus.PENDING)
    await follow(session, requested, me)
    await follow(session, fan, me)

    assert await service.accepted_followee_ids(session, me) == {friend, idol}
    assert await service.mutual_followee_ids(session, me) == {friend}
    assert await service.is_accepted_follower(session, fan, me) is True
    assert await service.is_accepted_follower(session, me, requested) is False
    assert await service.is_accepted_follower(session, me, fan) is False


async def test_follower_counts_are_capped_per_author(session: AsyncSession) -> None:
    star, regular, newcomer = [await _user(session) for _ in range(3)]
    fans = [await _user(session) for _ in range(5)]
    for fan in fans:
        await follow(session, fan, star)
    await follow(session, fans[0], regular)
    await follow(session, fans[1], regular, status=FollowStatus.PENDING)

    with captured_sql(session) as statements:
        capped = await service.accepted_follower_count_capped(
            session, [star, regular, newcomer], cap=3
        )
    uncapped = await service.accepted_follower_count_capped(session, [star, regular], cap=100)

    assert capped == {star: 3, regular: 1, newcomer: 0}
    assert uncapped == {star: 5, regular: 1}
    assert any("LATERAL" in statement and "LIMIT" in statement for statement in statements)
    assert await service.accepted_follower_count_capped(session, [], cap=3) == {}
    with pytest.raises(ValueError, match="cap"):
        await service.accepted_follower_count_capped(session, [star], cap=0)


# --- Blocks and viewer state ----------------------------------------------------------


async def test_block_relations_cover_both_directions(session: AsyncSession) -> None:
    me, blocked, blocker, bystander = [await _user(session) for _ in range(4)]
    await block(session, me, blocked)
    await block(session, blocker, me)
    await block(session, blocker, bystander)

    assert await service.block_relations(session, me) == {blocked, blocker}
    assert await service.block_relations(session, bystander) == {blocker}
    assert await service.is_blocked_between(session, me, blocked) is True
    assert await service.is_blocked_between(session, blocked, me) is True
    assert await service.is_blocked_between(session, me, blocker) is True
    assert await service.is_blocked_between(session, me, bystander) is False


async def test_liked_and_bookmarked_posts_of_a_viewer(session: AsyncSession) -> None:
    viewer, author = await _user(session), await _user(session)
    liked, saved, both, neither = [await create_post(session, author_id=author) for _ in range(4)]
    await like(session, viewer, liked.id)
    await like(session, viewer, both.id)
    await like(session, author, saved.id)
    await bookmark(session, viewer, saved.id)
    await bookmark(session, viewer, both.id)
    post_ids = [liked.id, saved.id, both.id, neither.id]

    assert await service.liked_post_ids(session, viewer, post_ids) == {liked.id, both.id}
    assert await service.bookmarked_post_ids(session, viewer, post_ids) == {saved.id, both.id}
    assert await service.liked_post_ids(session, viewer, []) == set()
    assert await service.bookmarked_post_ids(session, viewer, []) == set()


# --- Profile privacy ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("profile", "viewer", "expected"),
    [
        (None, "anonymous", True),
        (ProfileVisibility.PUBLIC, "anonymous", True),
        (ProfileVisibility.PUBLIC, "stranger", True),
        (ProfileVisibility.FOLLOWERS, "anonymous", False),
        (ProfileVisibility.FOLLOWERS, "stranger", False),
        (ProfileVisibility.FOLLOWERS, "follower", True),
        (ProfileVisibility.FOLLOWERS, "requester", False),
        (ProfileVisibility.PRIVATE, "anonymous", False),
        (ProfileVisibility.PRIVATE, "stranger", False),
        (ProfileVisibility.PRIVATE, "follower", True),
        (ProfileVisibility.PRIVATE, "requester", False),
        (ProfileVisibility.PRIVATE, "owner", True),
        (ProfileVisibility.PUBLIC, "blocked_by_owner", False),
        (ProfileVisibility.PUBLIC, "blocking_owner", False),
        (ProfileVisibility.FOLLOWERS, "blocked_follower", False),
    ],
)
async def test_can_view_profile_matrix(
    session: AsyncSession, profile: ProfileVisibility | None, viewer: str, expected: bool
) -> None:
    owner = await _user(session)
    if profile is not None:
        await set_user_settings(session, owner, profile_visibility=profile)
    viewers: dict[str, uuid.UUID | None] = {"anonymous": None, "owner": owner}
    viewers["stranger"] = await _user(session)
    viewers["follower"] = await _user(session)
    await follow(session, viewers["follower"], owner)
    viewers["requester"] = await _user(session)
    await follow(session, viewers["requester"], owner, status=FollowStatus.PENDING)
    viewers["blocked_by_owner"] = await _user(session)
    await block(session, owner, viewers["blocked_by_owner"])
    viewers["blocking_owner"] = await _user(session)
    await block(session, viewers["blocking_owner"], owner)
    viewers["blocked_follower"] = await _user(session)
    await follow(session, viewers["blocked_follower"], owner)
    await block(session, owner, viewers["blocked_follower"])

    assert await service.can_view_profile(session, viewers[viewer], owner) is expected


@pytest.mark.parametrize("status", [UserStatus.FROZEN, UserStatus.BANNED, UserStatus.DELETED])
async def test_non_active_owners_are_invisible_to_everyone_else(
    session: AsyncSession, status: UserStatus
) -> None:
    owner = await _user(session, status=status)
    follower = await _user(session)
    await follow(session, follower, owner)

    assert await service.can_view_profile(session, None, owner) is False
    assert await service.can_view_profile(session, follower, owner) is False
    assert await service.can_view_profile(session, None, uuid.uuid4()) is False
