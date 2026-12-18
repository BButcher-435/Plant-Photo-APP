"""Phase 4 social read functions other modules use (viewer relations, comment
and post rows, open reports), the post media and bookmark tables, and the
counter invariant helpers of ``tests.invariants``."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.viewer import ANONYMOUS_VIEWER, ViewerRelations
from app.modules.auth.models import UserProfile
from app.modules.media.enums import MediaPurpose
from app.modules.social import service
from app.modules.social.enums import (
    ContentStatus,
    FollowStatus,
    ReportSource,
    ReportStatus,
    ReportTargetType,
)
from app.modules.social.models import Bookmark, Post
from tests.factories.auth import create_user
from tests.factories.media import insert_media_asset
from tests.factories.social import (
    attach_post_media,
    block,
    bookmark,
    bookmark_species,
    create_comment,
    create_post,
    create_report,
    follow,
    like,
)
from tests.factories.species import create_species
from tests.invariants import assert_post_counters_consistent, assert_profile_counters_consistent

pytestmark = pytest.mark.usefixtures("clean_database")


async def test_load_viewer_collects_accepted_followees_and_blocks(session: AsyncSession) -> None:
    viewer = await create_user(session)
    followed = await create_user(session)
    requested = await create_user(session)
    blocked = await create_user(session)
    blocker = await create_user(session)
    await follow(session, viewer.id, followed.id)
    await follow(session, viewer.id, requested.id, status=FollowStatus.PENDING)
    await block(session, viewer.id, blocked.id)
    await block(session, blocker.id, viewer.id)

    relations = await service.load_viewer(session, viewer.id)

    assert relations == ViewerRelations(
        user_id=viewer.id,
        followee_ids=frozenset({followed.id}),
        blocked_ids=frozenset({blocked.id, blocker.id}),
    )
    assert relations.follows(followed.id)
    assert not relations.follows(requested.id)
    assert await service.load_viewer(session, None) is ANONYMOUS_VIEWER
    await session.commit()


async def test_post_rows_carry_the_moderation_state(session: AsyncSession) -> None:
    author = await create_user(session)
    edited = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    published = await create_post(session, author_id=author.id, revision=3, edited_at=edited)
    held = await create_post(
        session, author_id=author.id, status=ContentStatus.HELD, moderation_reason="rule:links"
    )

    rows = await service.get_posts(session, [published.id, held.id, uuid.uuid4()])

    assert set(rows) == {published.id, held.id}
    assert (rows[published.id].status, rows[published.id].revision) == (
        ContentStatus.PUBLISHED,
        3,
    )
    assert rows[published.id].edited_at == edited
    assert rows[published.id].moderation_reason is None
    assert rows[published.id].is_feed_eligible is True
    assert (rows[held.id].status, rows[held.id].moderation_reason) == (
        ContentStatus.HELD,
        "rule:links",
    )
    assert rows[held.id].is_feed_eligible is False
    await session.commit()


async def test_comment_rows_never_carry_text(session: AsyncSession) -> None:
    author = await create_user(session)
    post = await create_post(session, author_id=author.id)
    parent = await create_comment(session, post_id=post.id, author_id=author.id, body="Gizli")
    reply = await create_comment(
        session, post_id=post.id, author_id=author.id, parent_id=parent.id, deleted=True
    )

    rows = await service.get_comments(session, [parent.id, reply.id, uuid.uuid4()])

    assert set(rows) == {parent.id, reply.id}
    assert rows[parent.id] == service.CommentRow(
        id=parent.id,
        post_id=post.id,
        author_id=author.id,
        parent_id=None,
        status=ContentStatus.PUBLISHED,
        created_at=parent.created_at,
        is_deleted=False,
    )
    assert rows[reply.id].parent_id == parent.id
    assert rows[reply.id].is_deleted is True
    assert "Gizli" not in repr(rows)
    assert await service.get_comments(session, []) == {}
    await session.commit()


async def test_open_reports_by_target(session: AsyncSession) -> None:
    reporter = await create_user(session)
    owner = await create_user(session)
    open_post, reviewing_post, closed_post, clean_post = (uuid.uuid4() for _ in range(4))
    await create_report(
        session,
        target_type=ReportTargetType.POST,
        target_id=open_post,
        reporter_id=reporter.id,
        target_owner_id=owner.id,
    )
    await create_report(
        session,
        target_type=ReportTargetType.POST,
        target_id=reviewing_post,
        source=ReportSource.SYSTEM,
        status=ReportStatus.REVIEWING,
        target_owner_id=owner.id,
    )
    await create_report(
        session,
        target_type=ReportTargetType.POST,
        target_id=closed_post,
        reporter_id=reporter.id,
        status=ReportStatus.DISMISSED,
    )
    # Same id, other target type: not a post report.
    await create_report(
        session, target_type=ReportTargetType.COMMENT, target_id=clean_post, reporter_id=owner.id
    )

    targets = await service.open_report_target_ids(
        session, ReportTargetType.POST, [open_post, reviewing_post, closed_post, clean_post]
    )

    assert targets == {open_post, reviewing_post}
    assert await service.has_open_report(session, ReportTargetType.POST, open_post)
    assert not await service.has_open_report(session, ReportTargetType.POST, closed_post)
    assert not await service.has_open_report(session, ReportTargetType.POST, clean_post)
    assert await service.has_open_report(session, ReportTargetType.COMMENT, clean_post)
    assert await service.open_report_target_ids(session, ReportTargetType.POST, []) == set()
    await session.commit()


async def test_a_photo_belongs_to_one_post_only(session: AsyncSession) -> None:
    author = await create_user(session)
    media_id = await insert_media_asset(session, purpose=MediaPurpose.POST, owner_id=author.id)
    first = await create_post(session, author_id=author.id)
    second = await create_post(session, author_id=author.id)
    await attach_post_media(session, first.id, [media_id])

    with pytest.raises(IntegrityError, match="uq_post_media_media_id"):
        await attach_post_media(session, second.id, [media_id])
    await session.rollback()


async def test_species_and_post_bookmarks_share_the_table(session: AsyncSession) -> None:
    user = await create_user(session)
    species = await create_species(session)
    post = await create_post(session, author_id=user.id)

    saved = await bookmark_species(session, user.id, species.id)
    await bookmark(session, user.id, post.id)

    rows = list(await session.scalars(sa.select(Bookmark).where(Bookmark.user_id == user.id)))
    await session.commit()
    assert {(row.species_id, row.post_id) for row in rows} == {
        (species.id, None),
        (None, post.id),
    }
    assert saved.species_id == species.id
    with pytest.raises(IntegrityError):
        await bookmark_species(session, user.id, species.id)
    await session.rollback()


# --- Counter invariants ---------------------------------------------------------------


async def _consistent_graph(session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
    author = await create_user(session)
    reader = await create_user(session)
    await follow(session, reader.id, author.id)
    post = await create_post(session, author_id=author.id, like_count=1, bookmark_count=1)
    await create_post(session, author_id=author.id, deleted=True)
    await like(session, reader.id, post.id)
    await bookmark(session, reader.id, post.id)
    parent = await create_comment(session, post_id=post.id, author_id=reader.id)
    await create_comment(session, post_id=post.id, author_id=author.id, parent_id=parent.id)
    await create_comment(session, post_id=post.id, author_id=author.id, deleted=True)
    await session.execute(sa.update(Post).where(Post.id == post.id).values(comment_count=2))
    await session.execute(
        sa.update(UserProfile)
        .where(UserProfile.user_id == author.id)
        .values(follower_count=1, post_count=1)
    )
    await session.execute(
        sa.update(UserProfile).where(UserProfile.user_id == reader.id).values(following_count=1)
    )
    await session.commit()
    return author.id, post.id


async def test_consistent_counters_pass(session: AsyncSession) -> None:
    await _consistent_graph(session)

    await assert_profile_counters_consistent(session)
    await assert_post_counters_consistent(session)
    await session.commit()


async def test_drifted_counters_are_reported(session: AsyncSession) -> None:
    author_id, post_id = await _consistent_graph(session)
    await session.execute(
        sa.update(UserProfile).where(UserProfile.user_id == author_id).values(post_count=5)
    )
    await session.execute(sa.update(Post).where(Post.id == post_id).values(comment_count=3))
    await session.commit()

    with pytest.raises(AssertionError, match=f"user {author_id}: .*posts 5 != 1"):
        await assert_profile_counters_consistent(session)
    with pytest.raises(AssertionError, match=f"post {post_id}: .*comments 3 != 2"):
        await assert_post_counters_consistent(session)
    await session.commit()
