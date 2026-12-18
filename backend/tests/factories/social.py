"""Social graph and posts for tests: follows, blocks, posts, likes, comments,
bookmarks and moderation reports.

Rows are inserted directly and committed unless ``commit=False``.
``create_post`` can backdate a post (``created_at``) and build deleted, held
or removed posts; it keeps ``is_feed_eligible`` consistent with ``status``
(a database CHECK ties them).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility
from app.core.orm import uuid7
from app.modules.social.enums import (
    ContentStatus,
    FollowStatus,
    ModerationAction,
    PostKind,
    ReportReason,
    ReportSource,
    ReportStatus,
    ReportTargetType,
)
from app.modules.social.models import (
    Bookmark,
    Comment,
    Follow,
    Like,
    ModerationReport,
    Post,
    PostMedia,
    UserBlock,
)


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
    is_feed_eligible: bool | None = None,
    status: ContentStatus | None = None,
    moderation_reason: str | None = None,
    revision: int = 0,
    edited_at: datetime | None = None,
    like_count: int = 0,
    comment_count: int = 0,
    bookmark_count: int = 0,
    commit: bool = True,
) -> Post:
    """Insert a post (an ``observation`` post needs ``observation_id``).

    ``status`` defaults to ``published``, or to ``removed`` (reason
    ``moderator``) for ``is_feed_eligible=False``; ``is_feed_eligible``
    follows ``status``. Passing both inconsistently raises ``ValueError``.
    """
    if status is None:
        status = ContentStatus.REMOVED if is_feed_eligible is False else ContentStatus.PUBLISHED
        if status is ContentStatus.REMOVED and moderation_reason is None:
            moderation_reason = "moderator"
    eligible = status is ContentStatus.PUBLISHED
    if is_feed_eligible is not None and is_feed_eligible != eligible:
        msg = "is_feed_eligible must be true exactly for published posts"
        raise ValueError(msg)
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
        is_feed_eligible=eligible,
        status=status,
        moderation_reason=moderation_reason,
        revision=revision,
        edited_at=edited_at,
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


async def bookmark_species(
    session: AsyncSession, user_id: uuid.UUID, species_id: uuid.UUID, *, commit: bool = True
) -> Bookmark:
    """``user_id`` saves the species card ``species_id``."""
    row = Bookmark(user_id=user_id, species_id=species_id)
    session.add(row)
    await session.flush()
    if commit:
        await session.commit()
    return row


async def attach_post_media(
    session: AsyncSession,
    post_id: uuid.UUID,
    media_ids: list[uuid.UUID],
    *,
    commit: bool = True,
) -> None:
    """Link ``media_ids`` to ``post_id`` in order (positions 0..n-1)."""
    for position, media_id in enumerate(media_ids):
        session.add(PostMedia(post_id=post_id, media_id=media_id, position=position))
    await session.flush()
    if commit:
        await session.commit()


async def create_comment(
    session: AsyncSession,
    *,
    post_id: uuid.UUID,
    author_id: uuid.UUID,
    body: str = "Harika bir gözlem!",
    parent_id: uuid.UUID | None = None,
    status: ContentStatus = ContentStatus.PUBLISHED,
    moderation_reason: str | None = None,
    deleted: bool = False,
    created_at: datetime | None = None,
    commit: bool = True,
) -> Comment:
    """Insert a comment (``parent_id`` makes it a reply); ``posts.comment_count`` is untouched."""
    values: dict[str, Any] = {}
    if created_at is not None:
        values["created_at"] = created_at
    comment = Comment(
        id=uuid7(),
        post_id=post_id,
        author_id=author_id,
        parent_id=parent_id,
        body=body,
        status=status,
        moderation_reason=moderation_reason,
        deleted_at=datetime.now(UTC) if deleted else None,
        **values,
    )
    session.add(comment)
    await session.flush()
    if commit:
        await session.commit()
    return comment


_REASON_PRIORITY = {
    ReportReason.SENSITIVE_LOCATION: 0,
    ReportReason.HARASSMENT: 1,
    ReportReason.INAPPROPRIATE: 2,
    ReportReason.COPYRIGHT: 2,
}


async def create_report(
    session: AsyncSession,
    *,
    target_type: ReportTargetType,
    target_id: uuid.UUID,
    reporter_id: uuid.UUID | None = None,
    target_owner_id: uuid.UUID | None = None,
    reason: ReportReason = ReportReason.SPAM,
    source: ReportSource = ReportSource.USER,
    rule_name: str | None = None,
    status: ReportStatus = ReportStatus.OPEN,
    action: ModerationAction | None = None,
    handled_by_id: uuid.UUID | None = None,
    details: str | None = None,
    commit: bool = True,
) -> ModerationReport:
    """Insert a moderation report consistent with the table's CHECKs.

    A ``system`` report gets ``rule_name`` (default ``"test_rule"``) and no
    reporter; a resolved status (``actioned``/``dismissed``) gets an action
    and ``handled_at``.
    """
    resolved = status in {ReportStatus.ACTIONED, ReportStatus.DISMISSED}
    if source is ReportSource.SYSTEM:
        reporter_id = None
        rule_name = rule_name or "test_rule"
    else:
        rule_name = None
    if resolved and action is None:
        action = (
            ModerationAction.DISMISS
            if status is ReportStatus.DISMISSED
            else ModerationAction.REMOVE_CONTENT
        )
    report = ModerationReport(
        id=uuid7(),
        reporter_id=reporter_id,
        target_type=target_type,
        target_id=target_id,
        target_owner_id=target_owner_id,
        reason=reason,
        details=details,
        status=status,
        source=source,
        rule_name=rule_name,
        priority=_REASON_PRIORITY.get(reason, 3),
        action=action if resolved else None,
        handled_by_id=handled_by_id if resolved else None,
        handled_at=datetime.now(UTC) if resolved else None,
    )
    session.add(report)
    await session.flush()
    if commit:
        await session.commit()
    return report
