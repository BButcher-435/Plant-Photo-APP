"""Social graph and posts for tests: follows, blocks, posts, likes and bookmarks.

Rows are inserted directly (Phase 4 owns the social endpoints) and committed
unless ``commit=False``. ``create_post`` can backdate a post
(``created_at``) and build deleted or moderated (not feed eligible) posts.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility
from app.core.orm import uuid7
from app.modules.social.enums import FollowStatus, PostKind
from app.modules.social.models import Bookmark, Follow, Like, Post, UserBlock


async def follow(
    session: AsyncSession,
    follower_id: uuid.UUID,
    followee_id: uuid.UUID,
    *,
    status: FollowStatus = FollowStatus.ACCEPTED,
    commit: bool = True,
) -> None:
    """``follower_id`` follows ``followee_id`` (``pending``: an unanswered request)."""
    session.add(
        Follow(
            follower_id=follower_id,
            followee_id=followee_id,
            status=status,
            accepted_at=datetime.now(UTC) if status is FollowStatus.ACCEPTED else None,
        )
    )
    await session.flush()
    if commit:
        await session.commit()


async def block(
    session: AsyncSession, blocker_id: uuid.UUID, blocked_id: uuid.UUID, *, commit: bool = True
) -> None:
    """``blocker_id`` blocks ``blocked_id``."""
    session.add(UserBlock(blocker_id=blocker_id, blocked_id=blocked_id))
    await session.flush()
    if commit:
        await session.commit()


async def create_post(
    session: AsyncSession,
    *,
    author_id: uuid.UUID,
    kind: PostKind = PostKind.NOTE,
    body: str | None = "Doğada güzel bir gün.",
    observation_id: uuid.UUID | None = None,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    created_at: datetime | None = None,
    deleted: bool = False,
    is_feed_eligible: bool = True,
    like_count: int = 0,
    comment_count: int = 0,
    bookmark_count: int = 0,
    commit: bool = True,
) -> Post:
    """Insert a post (an ``observation`` post needs ``observation_id``)."""
    values: dict[str, Any] = {}
    if created_at is not None:
        values["created_at"] = created_at
    post = Post(
        id=uuid7(),
        author_id=author_id,
        kind=kind,
        observation_id=observation_id,
        body=body,
        visibility=visibility,
        like_count=like_count,
        comment_count=comment_count,
        bookmark_count=bookmark_count,
        is_feed_eligible=is_feed_eligible,
        deleted_at=datetime.now(UTC) if deleted else None,
        **values,
    )
    session.add(post)
    await session.flush()
    if commit:
        await session.commit()
    return post


async def like(
    session: AsyncSession, user_id: uuid.UUID, post_id: uuid.UUID, *, commit: bool = True
) -> None:
    """``user_id`` likes ``post_id`` (the counter is not touched)."""
    session.add(Like(user_id=user_id, post_id=post_id))
    await session.flush()
    if commit:
        await session.commit()


async def bookmark(
    session: AsyncSession, user_id: uuid.UUID, post_id: uuid.UUID, *, commit: bool = True
) -> None:
    """``user_id`` bookmarks ``post_id`` (the counter is not touched)."""
    session.add(Bookmark(user_id=user_id, post_id=post_id))
    await session.flush()
    if commit:
        await session.commit()
