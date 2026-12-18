"""Row values the social module's internal modules share (posts and comments).

:class:`PostRow` is what other modules (feed, notifications, reports) see of a
post; :class:`CommentRow` never carries the comment's text. The column tuples
are the single definition of what a row read selects, so every query builds
the same values.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from app.core.enums import ContentVisibility
from app.modules.social.enums import ContentStatus, PostKind, ReportStatus
from app.modules.social.models import Comment, Post

# Visibilities an observation share post may have (private content never
# becomes a post).
SHAREABLE_VISIBILITIES: Final = frozenset({ContentVisibility.PUBLIC, ContentVisibility.FOLLOWERS})
# Visibilities a user's photo or note post may have (decision D3).
USER_POST_VISIBILITIES: Final = SHAREABLE_VISIBILITIES
# Report statuses that keep a report open (the moderation queue).
OPEN_REPORT_STATUSES: Final = frozenset({ReportStatus.OPEN, ReportStatus.REVIEWING})


@dataclass(frozen=True, slots=True)
class PostRef:
    """The live share post of an observation; ``created`` when this call inserted it."""

    post_id: uuid.UUID
    created: bool


@dataclass(frozen=True, slots=True)
class PostRow:
    """A post as the feed sees it (``is_deleted`` for soft-deleted posts).

    ``is_feed_eligible`` is true exactly when ``status`` is ``published``;
    ``revision`` changes with every change of status, visibility or deletion.
    """

    id: uuid.UUID
    author_id: uuid.UUID
    kind: PostKind
    observation_id: uuid.UUID | None
    body: str | None
    visibility: ContentVisibility
    like_count: int
    comment_count: int
    bookmark_count: int
    is_feed_eligible: bool
    created_at: datetime
    is_deleted: bool
    status: ContentStatus = ContentStatus.PUBLISHED
    revision: int = 0
    edited_at: datetime | None = None
    moderation_reason: str | None = None

    @property
    def is_counted(self) -> bool:
        """Whether the post counts in its author's ``post_count`` (live and published)."""
        return not self.is_deleted and self.status is ContentStatus.PUBLISHED


POST_COLUMNS: Final[tuple[Any, ...]] = (
    Post.id,
    Post.author_id,
    Post.kind,
    Post.observation_id,
    Post.body,
    Post.visibility,
    Post.like_count,
    Post.comment_count,
    Post.bookmark_count,
    Post.is_feed_eligible,
    Post.created_at,
    Post.deleted_at,
    Post.status,
    Post.revision,
    Post.edited_at,
    Post.moderation_reason,
)


def post_row(row: Any) -> PostRow:
    """The :class:`PostRow` of a result row selected with :data:`POST_COLUMNS`."""
    return PostRow(
        id=row.id,
        author_id=row.author_id,
        kind=PostKind(row.kind),
        observation_id=row.observation_id,
        body=row.body,
        visibility=ContentVisibility(row.visibility),
        like_count=row.like_count,
        comment_count=row.comment_count,
        bookmark_count=row.bookmark_count,
        is_feed_eligible=row.is_feed_eligible,
        created_at=row.created_at,
        is_deleted=row.deleted_at is not None,
        status=ContentStatus(row.status),
        revision=row.revision,
        edited_at=row.edited_at,
        moderation_reason=row.moderation_reason,
    )


@dataclass(frozen=True, slots=True)
class ViewedPost:
    """A post with the viewer's own like and bookmark state."""

    post: PostRow
    liked: bool
    bookmarked: bool


@dataclass(frozen=True, slots=True)
class CommentRow:
    """A comment as other modules see it (never its text)."""

    id: uuid.UUID
    post_id: uuid.UUID
    author_id: uuid.UUID
    parent_id: uuid.UUID | None
    status: ContentStatus
    created_at: datetime
    is_deleted: bool

    @property
    def is_live_published(self) -> bool:
        return not self.is_deleted and self.status is ContentStatus.PUBLISHED


COMMENT_COLUMNS: Final[tuple[Any, ...]] = (
    Comment.id,
    Comment.post_id,
    Comment.author_id,
    Comment.parent_id,
    Comment.status,
    Comment.created_at,
    Comment.deleted_at,
)


def comment_row(row: Any) -> CommentRow:
    """The :class:`CommentRow` of a result row selected with :data:`COMMENT_COLUMNS`."""
    return CommentRow(
        id=row.id,
        post_id=row.post_id,
        author_id=row.author_id,
        parent_id=row.parent_id,
        status=ContentStatus(row.status),
        created_at=row.created_at,
        is_deleted=row.deleted_at is not None,
    )
