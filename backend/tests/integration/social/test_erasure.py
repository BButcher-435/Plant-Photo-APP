"""``erase_user_social``: the social step of an account erasure (contract 9.10, E3).

The erased user's likes, bookmarks, comments, posts, follow edges and blocks
go in batches; every counterpart's counters follow (the counter invariants
hold afterwards), other users' replies stay under a wiped comment, reports
stay, and a rerun after a crash continues where it stopped.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User, UserProfile
from app.modules.social import service
from app.modules.social.enums import FollowStatus, PostKind, ReportTargetType
from app.modules.social.models import (
    Bookmark,
    Comment,
    Follow,
    Like,
    ModerationReport,
    Post,
    UserBlock,
)
from app.modules.social.records import CommentRow, PostRow
from tests.factories.auth import create_user
from tests.factories.social import create_report, follow
from tests.factories.species import create_species

pytestmark = pytest.mark.usefixtures("counters_consistent")

# Items the world below gives the erased user: 1 like, 2 bookmarks (a post
# and a species card), 3 comments, 1 post, 3 follow edges, 1 block.
ERASED_ITEMS = 11


@dataclass(frozen=True)
class World:
    """Ids and rows only: a rolled back transaction expires ORM objects."""

    erased_id: uuid.UUID
    alice_id: uuid.UUID
    bora_id: uuid.UUID
    alice_post: PostRow
    erased_post: PostRow
    replied: CommentRow
    reply_by_bora: CommentRow
    lone: CommentRow
    bora_top: CommentRow
    erased_reply: CommentRow


async def _note(session: AsyncSession, author: User, body: str) -> PostRow:
    post = await service.create_post(
        session,
        author_id=author.id,
        kind=PostKind.NOTE,
        body=body,
        visibility=ContentVisibility.PUBLIC,
    )
    await session.commit()
    return post


async def _comment(
    session: AsyncSession,
    post: PostRow,
    author: User,
    body: str,
    parent: CommentRow | None = None,
) -> CommentRow:
    comment = await service.create_comment(
        session,
        post=post,
        author_id=author.id,
        body=body,
        parent_id=parent.id if parent is not None else None,
        hold=None,
    )
    await session.commit()
    return comment


async def _world(session: AsyncSession, settings: Settings) -> World:
    erased, alice, bora, cem, deniz = [
        await create_user(session, settings=settings.security) for _ in range(5)
    ]
    alice_post = await _note(session, alice, "Bahçede ilk lale")
    erased_post = await _note(session, erased, "Silinecek bir not")
    species = await create_species(session)
    await session.commit()

    await service.like_post(session, user_id=erased.id, post=alice_post)
    await service.bookmark_post(session, user_id=erased.id, post=alice_post)
    await service.bookmark_species(session, user_id=erased.id, species_id=species.id)
    await service.like_post(session, user_id=alice.id, post=erased_post)
    await service.bookmark_post(session, user_id=bora.id, post=erased_post)
    await session.commit()

    replied = await _comment(session, alice_post, erased, "Cevaplanan yorum")
    reply_by_bora = await _comment(session, alice_post, bora, "Bora cevap verdi", replied)
    lone = await _comment(session, alice_post, erased, "Tek kalan yorum")
    bora_top = await _comment(session, alice_post, bora, "Bora da yorumladi")
    erased_reply = await _comment(session, alice_post, erased, "Silinen cevap", bora_top)
    await _comment(session, erased_post, alice, "Alice notu begendi")

    await service.follow_user(session, follower_id=erased.id, followee_id=alice.id)
    await service.follow_user(session, follower_id=bora.id, followee_id=erased.id)
    await session.commit()
    await follow(session, cem.id, erased.id, status=FollowStatus.PENDING)
    await service.block_user(session, blocker_id=deniz.id, blocked_id=erased.id, max_blocks=10)
    await session.commit()
    await create_report(
        session,
        target_type=ReportTargetType.COMMENT,
        target_id=replied.id,
        reporter_id=alice.id,
        target_owner_id=erased.id,
    )
    return World(
        erased_id=erased.id,
        alice_id=alice.id,
        bora_id=bora.id,
        alice_post=alice_post,
        erased_post=erased_post,
        replied=replied,
        reply_by_bora=reply_by_bora,
        lone=lone,
        bora_top=bora_top,
        erased_reply=erased_reply,
    )


async def _erase(session: AsyncSession, user_id: uuid.UUID, *, crash_at: int | None) -> int:
    """Call the erasure until it returns 0 (one transaction per call).

    The call numbered ``crash_at`` is rolled back instead of committed.
    """
    handled = 0
    for call in range(100):
        count = await service.erase_user_social(session, user_id, limit=2)
        if call == crash_at:
            await session.rollback()
            continue
        await session.commit()
        if count == 0:
            return handled
        handled += count
    pytest.fail("the erasure did not finish")


async def _rows(session: AsyncSession, model: Any, *where: sa.ColumnElement[bool]) -> int:
    """How many rows of ``model`` match ``where``."""
    statement = sa.select(sa.func.count()).select_from(model).where(*where)
    return int(await session.scalar(statement) or 0)


async def _anonymise(session: AsyncSession, user_id: uuid.UUID) -> None:
    """The rest of the account erasure: the profile goes, the account is anonymised."""
    await session.execute(sa.delete(UserProfile).where(UserProfile.user_id == user_id))
    await session.execute(
        sa.update(User)
        .where(User.id == user_id)
        .values(status=UserStatus.DELETED, email=None, password_hash=None)
    )
    await session.commit()


@pytest.mark.parametrize("crash_at", [None, 0, 3])
async def test_erasure_removes_the_users_social_data_and_keeps_counters_exact(
    session: AsyncSession, api_settings: Settings, crash_at: int | None
) -> None:
    world = await _world(session, api_settings)
    erased_id = world.erased_id
    reports = await _rows(session, ModerationReport)

    assert await _erase(session, erased_id, crash_at=crash_at) == ERASED_ITEMS

    mine = {
        Like: Like.user_id == erased_id,
        Bookmark: Bookmark.user_id == erased_id,
        Post: Post.author_id == erased_id,
        Follow: sa.or_(Follow.follower_id == erased_id, Follow.followee_id == erased_id),
        UserBlock: sa.or_(UserBlock.blocker_id == erased_id, UserBlock.blocked_id == erased_id),
    }
    for model, condition in mine.items():
        assert await _rows(session, model, condition) == 0
    # The erased post's likes, bookmarks and comments went with it.
    for model in (Like, Bookmark, Comment):
        assert await _rows(session, model, model.post_id == world.erased_post.id) == 0

    comments = {
        row.id: row
        for row in await session.execute(
            sa.select(Comment.id, Comment.body, Comment.deleted_at).where(
                Comment.post_id == world.alice_post.id
            )
        )
    }
    assert set(comments) == {world.replied.id, world.reply_by_bora.id, world.bora_top.id}
    wiped = comments[world.replied.id]
    assert (wiped.body, wiped.deleted_at is not None) == ("", True)
    assert comments[world.reply_by_bora.id].deleted_at is None

    post = (await service.get_posts(session, [world.alice_post.id]))[world.alice_post.id]
    # Only Bora's top-level comment still counts (his reply's parent is deleted).
    assert (post.like_count, post.bookmark_count, post.comment_count) == (0, 0, 1)
    profiles = {
        row.user_id: row
        for row in await session.execute(
            sa.select(
                UserProfile.user_id, UserProfile.follower_count, UserProfile.following_count
            ).where(UserProfile.user_id.in_([world.alice_id, world.bora_id]))
        )
    }
    assert profiles[world.alice_id].follower_count == 0
    assert profiles[world.bora_id].following_count == 0
    assert await _rows(session, ModerationReport) == reports

    assert await service.erase_user_social(session, erased_id, limit=50) == 0
    await session.rollback()
    await _anonymise(session, erased_id)


async def test_the_batch_limit_must_be_positive(session: AsyncSession) -> None:
    with pytest.raises(ValueError, match="limit"):
        await service.erase_user_social(session, uuid.uuid4(), limit=0)
