"""Erasure of a deleted account's social data (step E3 of contract 9.10; internal module).

:func:`erase_user_social` is called repeatedly by the account erasure, one
transaction per call, until it returns 0. Each call handles at most
``limit`` items of the first kind that still has work, in this order:

1. likes by the user (their posts' ``like_count`` - 1);
2. bookmarks by the user (a post's ``bookmark_count`` - 1);
3. comments by the user: comments without replies are hard-deleted,
   comments with replies are soft-deleted with ``body = ''`` (the replies of
   other users stay); ``comment_count`` follows the delta rule of
   :mod:`app.modules.social.comments`;
4. posts by the user, hard-deleted (their likes, comments, bookmarks and
   ``post_media`` rows cascade);
5. follow edges in both directions (the counterparts' ``follower_count`` /
   ``following_count`` of accepted edges);
6. blocks in both directions.

Counterpart rows are locked in id order before they are decremented, and
every function selects only what remains, so a rerun continues where a
crash stopped. ``moderation_reports`` are untouched (audit trail).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, Final

import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.orm import uuid_in
from app.modules.social.comments import WIPED_BODY, comment_counted
from app.modules.social.enums import ContentStatus, FollowStatus
from app.modules.social.graph import adjust_follow_counters
from app.modules.social.models import Bookmark, Comment, Follow, Like, Post, UserBlock
from app.modules.social.records import COMMENT_COLUMNS, CommentRow, comment_row

logger = structlog.get_logger(__name__)

Step = Callable[[AsyncSession, uuid.UUID, int], Awaitable[int]]
# The names of the steps, in order (logs and tests).
STEP_NAMES: Final = ("likes", "bookmarks", "comments", "posts", "follows", "blocks")


async def _lock_posts(session: AsyncSession, post_ids: Iterable[uuid.UUID]) -> list[uuid.UUID]:
    """Lock the existing posts among ``post_ids`` in id order; their ids."""
    wanted = sorted(set(post_ids))
    if not wanted:
        return []
    rows = await session.scalars(
        sa.select(Post.id).where(uuid_in(Post.id, wanted)).order_by(Post.id).with_for_update()
    )
    return list(rows)


async def _decrement_posts(
    session: AsyncSession, deltas: dict[uuid.UUID, int], column: Any
) -> None:
    """``column - n`` (clamped at 0) per post, in id order (the rows are locked)."""
    for post_id in sorted(deltas):
        if deltas[post_id] == 0:
            continue
        await session.execute(
            sa.update(Post)
            .where(Post.id == post_id)
            .values({column: sa.func.greatest(column - deltas[post_id], 0)})
            .execution_options(synchronize_session=False)
        )


async def _erase_likes(session: AsyncSession, user_id: uuid.UUID, limit: int) -> int:
    post_ids = list(
        await session.scalars(
            sa.select(Like.post_id)
            .where(Like.user_id == user_id)
            .order_by(Like.post_id)
            .limit(limit)
        )
    )
    if not post_ids:
        return 0
    locked = await _lock_posts(session, post_ids)
    await session.execute(
        sa.delete(Like)
        .where(Like.user_id == user_id, uuid_in(Like.post_id, post_ids))
        .execution_options(synchronize_session=False)
    )
    await _decrement_posts(session, dict.fromkeys(locked, 1), Post.like_count)
    return len(post_ids)


async def _erase_bookmarks(session: AsyncSession, user_id: uuid.UUID, limit: int) -> int:
    rows = (
        await session.execute(
            sa.select(Bookmark.id, Bookmark.post_id)
            .where(Bookmark.user_id == user_id)
            .order_by(Bookmark.id)
            .limit(limit)
        )
    ).all()
    if not rows:
        return 0
    post_ids = [row.post_id for row in rows if row.post_id is not None]
    locked = await _lock_posts(session, post_ids)
    await session.execute(
        sa.delete(Bookmark)
        .where(uuid_in(Bookmark.id, [row.id for row in rows]))
        .execution_options(synchronize_session=False)
    )
    await _decrement_posts(session, dict.fromkeys(locked, 1), Post.bookmark_count)
    return len(rows)


def _has_replies(comment: Any) -> sa.ColumnElement[bool]:
    reply = aliased(Comment)
    return sa.exists().where(reply.parent_id == comment.id)


async def _counted_replies(session: AsyncSession, parent_id: uuid.UUID) -> int:
    count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(Comment)
        .where(
            Comment.parent_id == parent_id,
            Comment.deleted_at.is_(None),
            Comment.status == ContentStatus.PUBLISHED,
        )
    )
    return int(count or 0)


async def _erase_comments(session: AsyncSession, user_id: uuid.UUID, limit: int) -> int:
    pending = (
        await session.execute(
            sa.select(Comment.id, Comment.parent_id)
            .where(
                Comment.author_id == user_id,
                sa.or_(
                    ~_has_replies(Comment),
                    Comment.deleted_at.is_(None),
                    Comment.body != WIPED_BODY,
                ),
            )
            .order_by(Comment.id)
            .limit(limit)
        )
    ).all()
    if not pending:
        return 0
    # Lock the batch and the parents of its replies in id order (UUIDv7: a parent
    # is older than its replies, so this is parent before child as well).
    ids = {row.id for row in pending} | {row.parent_id for row in pending if row.parent_id}
    locked = {
        row.id: comment_row(row)
        for row in await session.execute(
            sa.select(*COMMENT_COLUMNS)
            .where(uuid_in(Comment.id, ids))
            .order_by(Comment.id)
            .with_for_update()
        )
    }
    deltas: dict[uuid.UUID, int] = {}
    # Replies first, then top-level comments: each weight is read after the
    # previous changes, so the deltas compose exactly.
    batch = sorted(
        (locked[row.id] for row in pending if row.id in locked),
        key=lambda comment: (comment.parent_id is None, comment.id),
    )
    for comment in batch:
        await _erase_comment(session, comment, locked, deltas)
    await _lock_posts(session, deltas)
    await _decrement_posts(session, deltas, Post.comment_count)
    return len(batch)


async def _erase_comment(
    session: AsyncSession,
    comment: CommentRow,
    locked: dict[uuid.UUID, CommentRow],
    deltas: dict[uuid.UUID, int],
) -> None:
    current = (
        await session.execute(sa.select(*COMMENT_COLUMNS).where(Comment.id == comment.id))
    ).first()
    if current is None:
        return
    row = comment_row(current)
    parent = locked.get(row.parent_id) if row.parent_id is not None else None
    if parent is not None:
        fresh = (
            await session.execute(sa.select(*COMMENT_COLUMNS).where(Comment.id == parent.id))
        ).first()
        parent = comment_row(fresh) if fresh is not None else None
    weight = 0
    if comment_counted(row, parent):
        weight = 1 if row.parent_id is not None else 1 + await _counted_replies(session, row.id)
    replies = await session.scalar(sa.select(_has_replies(Comment)).where(Comment.id == row.id))
    if replies:
        await session.execute(
            sa.update(Comment)
            .where(Comment.id == row.id)
            .values(body=WIPED_BODY, deleted_at=sa.func.coalesce(Comment.deleted_at, sa.func.now()))
            .execution_options(synchronize_session=False)
        )
    else:
        await session.execute(
            sa.delete(Comment)
            .where(Comment.id == row.id)
            .execution_options(synchronize_session=False)
        )
    if weight:
        deltas[row.post_id] = deltas.get(row.post_id, 0) + weight


async def _erase_posts(session: AsyncSession, user_id: uuid.UUID, limit: int) -> int:
    batch = sa.select(Post.id).where(Post.author_id == user_id).order_by(Post.id).limit(limit)
    deleted = list(
        await session.scalars(
            sa.delete(Post)
            .where(Post.id.in_(batch.scalar_subquery()))
            .returning(Post.id)
            .execution_options(synchronize_session=False)
        )
    )
    return len(deleted)


async def _erase_follows(session: AsyncSession, user_id: uuid.UUID, limit: int) -> int:
    edges = (
        await session.execute(
            sa.select(Follow.follower_id, Follow.followee_id, Follow.status)
            .where(sa.or_(Follow.follower_id == user_id, Follow.followee_id == user_id))
            .order_by(Follow.follower_id, Follow.followee_id)
            .limit(limit)
            .with_for_update()
        )
    ).all()
    if not edges:
        return 0
    await session.execute(
        sa.delete(Follow)
        .where(
            sa.tuple_(Follow.follower_id, Follow.followee_id).in_(
                [(edge.follower_id, edge.followee_id) for edge in edges]
            )
        )
        .execution_options(synchronize_session=False)
    )
    accepted = [
        (edge.follower_id, edge.followee_id)
        for edge in edges
        if FollowStatus(edge.status) is FollowStatus.ACCEPTED
    ]
    await adjust_follow_counters(session, accepted, sign=-1)
    return len(edges)


async def _erase_blocks(session: AsyncSession, user_id: uuid.UUID, limit: int) -> int:
    pairs = (
        await session.execute(
            sa.select(UserBlock.blocker_id, UserBlock.blocked_id)
            .where(sa.or_(UserBlock.blocker_id == user_id, UserBlock.blocked_id == user_id))
            .order_by(UserBlock.blocker_id, UserBlock.blocked_id)
            .limit(limit)
        )
    ).all()
    if not pairs:
        return 0
    await session.execute(
        sa.delete(UserBlock)
        .where(
            sa.tuple_(UserBlock.blocker_id, UserBlock.blocked_id).in_(
                [(pair.blocker_id, pair.blocked_id) for pair in pairs]
            )
        )
        .execution_options(synchronize_session=False)
    )
    return len(pairs)


_STEPS: Final[tuple[Step, ...]] = (
    _erase_likes,
    _erase_bookmarks,
    _erase_comments,
    _erase_posts,
    _erase_follows,
    _erase_blocks,
)


async def erase_user_social(session: AsyncSession, user_id: uuid.UUID, *, limit: int) -> int:
    """Erase up to ``limit`` items of the user's social data (module docstring).

    Returns how many items this call handled; 0 when nothing is left. The
    caller commits after each call.
    """
    if limit < 1:
        msg = "limit must be >= 1"
        raise ValueError(msg)
    for name, step in zip(STEP_NAMES, _STEPS, strict=True):
        handled = await step(session, user_id, limit)
        if handled:
            logger.info("social_erasure_batch", user_id=str(user_id), step=name, items=handled)
            return handled
    return 0
