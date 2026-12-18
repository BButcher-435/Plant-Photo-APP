"""The batched social reads of the feed read path (one query each): a viewer's
relations, posts with the viewer's likes and bookmarks, and the (id, created_at)
keys that rebuild timelines."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility
from app.modules.social import service
from app.modules.social.enums import FollowStatus
from tests.factories.auth import create_user
from tests.factories.social import block, bookmark, create_post, follow, like


async def _user(session: AsyncSession) -> uuid.UUID:
    return (await create_user(session)).id


async def test_viewer_relations_equal_the_three_separate_reads(session: AsyncSession) -> None:
    viewer, mutual, followed, pending, blocked, blocking, stranger = [
        await _user(session) for _ in range(7)
    ]
    await follow(session, viewer, mutual)
    await follow(session, mutual, viewer)
    await follow(session, viewer, followed)
    await follow(session, followed, viewer, status=FollowStatus.PENDING)
    await follow(session, viewer, pending, status=FollowStatus.PENDING)
    await block(session, viewer, blocked)
    await block(session, blocking, viewer)
    await follow(session, stranger, mutual)

    relations = await service.viewer_relations(session, viewer)

    assert relations.followee_ids == await service.accepted_followee_ids(session, viewer)
    assert relations.mutual_ids == await service.mutual_followee_ids(session, viewer)
    assert relations.blocked_ids == await service.block_relations(session, viewer)
    assert relations.followee_ids == {mutual, followed}
    assert relations.mutual_ids == {mutual}
    assert relations.blocked_ids == {blocked, blocking}
    assert await service.viewer_relations(session, stranger) == service.ViewerRelations(
        followee_ids=frozenset({mutual}), mutual_ids=frozenset(), blocked_ids=frozenset()
    )


async def test_posts_for_a_viewer_carry_their_like_and_bookmark_state(
    session: AsyncSession,
) -> None:
    author, viewer, other = [await _user(session) for _ in range(3)]
    liked, saved, both, plain = [
        (await create_post(session, author_id=author)).id for _ in range(4)
    ]
    deleted = (await create_post(session, author_id=author, deleted=True)).id
    await like(session, viewer, liked)
    await like(session, viewer, both)
    await bookmark(session, viewer, saved)
    await bookmark(session, viewer, both)
    await like(session, other, plain)
    missing = uuid.uuid4()

    viewed = await service.get_posts_for_viewer(
        session, [liked, saved, both, plain, deleted, missing], viewer
    )

    assert set(viewed) == {liked, saved, both, plain, deleted}
    assert {post_id: (item.liked, item.bookmarked) for post_id, item in viewed.items()} == {
        liked: (True, False),
        saved: (False, True),
        both: (True, True),
        plain: (False, False),
        deleted: (False, False),
    }
    plain_rows = await service.get_posts(session, viewed)
    assert {post_id: item.post for post_id, item in viewed.items()} == plain_rows
    assert await service.get_posts_for_viewer(session, [], viewer) == {}


async def test_recent_post_keys_are_the_ids_of_the_recent_posts(session: AsyncSession) -> None:
    authors = [await _user(session) for _ in range(3)]
    now = datetime.now(UTC)
    for index in range(12):
        await create_post(
            session,
            author_id=authors[index % 3],
            created_at=now - timedelta(minutes=index),
            visibility=ContentVisibility.FOLLOWERS if index % 4 == 0 else ContentVisibility.PUBLIC,
            deleted=index == 5,
            is_feed_eligible=index != 7,
        )
    since = now - timedelta(minutes=10)

    for limit in (3, 50):
        rows = await service.recent_posts_of_authors(session, authors, since=since, limit=limit)
        keys = await service.recent_post_keys_of_authors(session, authors, since=since, limit=limit)
        assert keys == [(row.id, row.created_at) for row in rows]
        public_rows = await service.recent_public_posts(session, since=since, limit=limit)
        public_keys = await service.recent_public_post_keys(session, since=since, limit=limit)
        assert public_keys == [(row.id, row.created_at) for row in public_rows]
    # Minutes 0..10 are recent; the deleted (5) and the ineligible (7) post are not live.
    assert (
        len(await service.recent_post_keys_of_authors(session, authors, since=since, limit=50)) == 9
    )
    assert await service.recent_post_keys_of_authors(session, [], since=since, limit=5) == []
