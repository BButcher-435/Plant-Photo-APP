"""Comments: two levels, held and removed states, exact counters (internal module of ``social``).

A comment is top level (``parent_id`` NULL) or a reply to a top-level comment
of the same post; comments cannot be edited (decision D11).

Visibility (contract 15.6, decision D74): a comment is visible to a viewer
exactly when its post is visible to the viewer
(:func:`~app.modules.social.posts.post_visible`), it is live, it is
``published`` or the viewer wrote it, its parent (if any) is visible to the
viewer by the same rule, and the viewer wrote it or its author is active and
in no block relation with the viewer. Profile privacy does not hide
comments.

Counting: ``posts.comment_count`` counts the live published comments whose
parent (if any) is live and published, whoever the viewer is
(:func:`comment_counted`). Deleting or removing a counted top-level comment
subtracts 1 plus its counted replies (the replies stay, hidden); a counted
reply subtracts 1; restoring adds the same back.

Locks: every comment write locks the parent first (``FOR SHARE`` for a
reply's write, ``FOR UPDATE`` when the top-level comment itself changes),
then the comment, then the post row (lock order of contract 15.6), so a
reply and its parent never change concurrently and the counter deltas
compose exactly.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Any, Final

import sqlalchemy as sa
import structlog
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import viewer as core_viewer
from app.core.moderation import RuleFinding
from app.core.orm import uuid7, uuid_in
from app.events.events import CommentPublished
from app.events.outbox import record_event
from app.modules.auth import service as auth_service
from app.modules.social.enums import ContentStatus, ReportTargetType
from app.modules.social.errors import CommentNotFoundError, InvalidParentError, PostNotFoundError
from app.modules.social.holds import MODERATOR_REASON, has_open_report, held_reason, hold_for_review
from app.modules.social.models import Comment, Post
from app.modules.social.paging import Key, ScanResult, scan_page
from app.modules.social.posts import visible_posts
from app.modules.social.records import COMMENT_COLUMNS, CommentRow, PostRow, comment_row

logger = structlog.get_logger(__name__)

COMMENTS_CURSOR_SCOPE: Final = "social.comments"
REPLIES_CURSOR_SCOPE: Final = "social.replies"
# The body of a deleted comment once its content is wiped.
WIPED_BODY: Final = ""


@dataclass(frozen=True, slots=True)
class CommentView:
    """A comment as the API renders it (with its text)."""

    row: CommentRow
    body: str = ""

    @property
    def id(self) -> uuid.UUID:
        return self.row.id


_VIEW_COLUMNS: Final[tuple[Any, ...]] = (*COMMENT_COLUMNS, Comment.body)


def _view(row: Any) -> CommentView:
    return CommentView(row=comment_row(row), body=row.body)


def comment_counted(comment: CommentRow, parent: CommentRow | None) -> bool:
    """Whether the comment counts in ``posts.comment_count`` (module docstring; pure).

    ``parent`` is the comment's parent (``None`` for a top-level comment).
    """
    if not comment.is_live_published:
        return False
    return parent is None or parent.is_live_published


def comment_visible(
    viewer: core_viewer.ViewerRelations,
    comment: CommentRow,
    *,
    post_visible: bool,
    parent_visible: bool,
    author_active: bool,
) -> bool:
    """The comment visibility rule over known facts (module docstring; pure).

    ``parent_visible`` is True for a top-level comment.
    """
    if not post_visible or comment.is_deleted or not parent_visible:
        return False
    own = viewer.is_self(comment.author_id)
    if comment.status is not ContentStatus.PUBLISHED and not own:
        return False
    return own or (author_active and not viewer.blocks(comment.author_id))


async def get_comments(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, CommentRow]:
    """:class:`CommentRow` of the existing comments among ``ids`` (deleted ones included)."""
    wanted = list(set(ids))
    if not wanted:
        return {}
    rows = await session.execute(sa.select(*COMMENT_COLUMNS).where(uuid_in(Comment.id, wanted)))
    return {row.id: comment_row(row) for row in rows}


async def visible_comments(
    session: AsyncSession,
    viewer: core_viewer.ViewerRelations,
    comment_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, CommentRow]:
    """The comments among ``comment_ids`` the viewer may see (module docstring).

    A fixed number of queries: the comments and their parents, the posts'
    visibility (:func:`~app.modules.social.posts.visible_posts`) and the
    authors' account state.
    """
    comments = await get_comments(session, comment_ids)
    if not comments:
        return {}
    parent_ids = {row.parent_id for row in comments.values() if row.parent_id is not None}
    parents = await get_comments(session, parent_ids - comments.keys())
    known = {**parents, **comments}
    posts = await visible_posts(session, viewer, {row.post_id for row in known.values()})
    authors = {row.author_id for row in known.values() if not viewer.is_self(row.author_id)}
    active = await auth_service.active_user_ids(session, authors)

    def visible(row: CommentRow, parent_visible: bool) -> bool:
        return comment_visible(
            viewer,
            row,
            post_visible=row.post_id in posts,
            parent_visible=parent_visible,
            author_active=row.author_id in active,
        )

    result: dict[uuid.UUID, CommentRow] = {}
    for comment_id, row in comments.items():
        parent_ok = True
        if row.parent_id is not None:
            parent = known.get(row.parent_id)
            parent_ok = parent is not None and visible(parent, True)
        if visible(row, parent_ok):
            result[comment_id] = row
    return result


# --- Writes ---------------------------------------------------------------------------------


async def _lock_comment(
    session: AsyncSession, comment_id: uuid.UUID, *, share: bool = False
) -> CommentRow | None:
    query = sa.select(*COMMENT_COLUMNS).where(Comment.id == comment_id)
    query = query.with_for_update(read=True) if share else query.with_for_update()
    row = (await session.execute(query)).first()
    return comment_row(row) if row is not None else None


async def _counted_replies(session: AsyncSession, parent_id: uuid.UUID) -> int:
    """Live published replies of a top-level comment."""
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


async def _add_to_comment_count(session: AsyncSession, post_id: uuid.UUID, delta: int) -> None:
    """``comment_count + delta`` clamped at 0 (deletions and moderation; post state ignored)."""
    if delta == 0:
        return
    await session.execute(
        sa.update(Post)
        .where(Post.id == post_id)
        .values(comment_count=sa.func.greatest(Post.comment_count + delta, 0))
        .execution_options(synchronize_session=False)
    )


async def create_comment(
    session: AsyncSession,
    *,
    post: PostRow,
    author_id: uuid.UUID,
    body: str,
    parent_id: uuid.UUID | None,
    hold: RuleFinding | None,
) -> CommentRow:
    """Store a comment on an interactable post; the caller commits.

    The caller has checked that ``post`` is interactable for the author and
    that the parent (if any) is a visible top-level comment of the post. The
    parent is locked ``FOR SHARE`` first (a parent deleted meanwhile: 404
    ``comment_not_found``). The post must still be live and published (a
    guarded ``UPDATE ... RETURNING`` that also adds 1 for a counted comment;
    no row: 404 ``post_not_found``). A published comment records
    ``comment.published``; a held one (``hold``) files a system report and
    records nothing.
    """
    parent: CommentRow | None = None
    if parent_id is not None:
        parent = await _lock_comment(session, parent_id, share=True)
        if parent is None or parent.is_deleted:
            raise CommentNotFoundError
        if parent.post_id != post.id or parent.parent_id is not None:
            raise InvalidParentError
    status = ContentStatus.HELD if hold is not None else ContentStatus.PUBLISHED
    row = (
        await session.execute(
            pg_insert(Comment)
            .values(
                id=uuid7(),
                post_id=post.id,
                author_id=author_id,
                parent_id=parent_id,
                body=body,
                status=status,
                moderation_reason=held_reason(hold) if hold is not None else None,
            )
            .returning(*COMMENT_COLUMNS)
        )
    ).one()
    comment = comment_row(row)
    delta = 1 if comment_counted(comment, parent) else 0
    guarded = await session.scalar(
        sa.update(Post)
        .where(
            Post.id == post.id,
            Post.deleted_at.is_(None),
            Post.status == ContentStatus.PUBLISHED,
        )
        .values(comment_count=Post.comment_count + delta)
        .returning(Post.id)
        .execution_options(synchronize_session=False)
    )
    if guarded is None:
        raise PostNotFoundError
    if hold is not None:
        await hold_for_review(
            session,
            target_type=ReportTargetType.COMMENT,
            target_id=comment.id,
            owner_id=author_id,
            finding=hold,
        )
    else:
        record_event(
            session,
            CommentPublished(
                comment_id=comment.id,
                post_id=post.id,
                post_author_id=post.author_id,
                author_id=author_id,
                parent_id=parent.id if parent is not None else None,
                parent_author_id=parent.author_id if parent is not None else None,
            ),
        )
    return comment


async def _lock_with_parent(
    session: AsyncSession, comment_id: uuid.UUID
) -> tuple[CommentRow, CommentRow | None] | None:
    """Lock the comment's parent (``FOR SHARE``) then the comment (``FOR UPDATE``)."""
    found = (await get_comments(session, [comment_id])).get(comment_id)
    if found is None:
        return None
    parent: CommentRow | None = None
    if found.parent_id is not None:
        parent = await _lock_comment(session, found.parent_id, share=True)
    comment = await _lock_comment(session, comment_id)
    if comment is None:
        return None
    return comment, parent


async def _counted_weight(
    session: AsyncSession, comment: CommentRow, parent: CommentRow | None
) -> int:
    """What the comment contributes to ``comment_count`` now (1 plus counted replies
    for a counted top-level comment, 1 for a counted reply, else 0)."""
    if not comment_counted(comment, parent):
        return 0
    if comment.parent_id is None:
        return 1 + await _counted_replies(session, comment.id)
    return 1


async def _post_author(session: AsyncSession, post_id: uuid.UUID) -> uuid.UUID | None:
    found: uuid.UUID | None = await session.scalar(
        sa.select(Post.author_id).where(Post.id == post_id)
    )
    return found


async def delete_comment(
    session: AsyncSession, *, comment_id: uuid.UUID, user_id: uuid.UUID
) -> bool:
    """``DELETE /comments/{comment_id}`` by the comment's or the post's author.

    404 ``comment_not_found`` for an unknown comment or another caller;
    already deleted: False (204). Under the locks: soft delete, the counter
    by the delta rule, and the body wiped to ``''`` at once unless the
    comment has an open report (then on ``release``). The caller commits.
    """
    locked = await _lock_with_parent(session, comment_id)
    if locked is None:
        raise CommentNotFoundError
    comment, parent = locked
    if comment.author_id != user_id and await _post_author(session, comment.post_id) != user_id:
        raise CommentNotFoundError
    if comment.is_deleted:
        return False
    weight = await _counted_weight(session, comment, parent)
    values: dict[str, Any] = {"deleted_at": sa.func.now()}
    if not await has_open_report(session, ReportTargetType.COMMENT, comment.id):
        values["body"] = WIPED_BODY
    await session.execute(
        sa.update(Comment)
        .where(Comment.id == comment.id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    await _add_to_comment_count(session, comment.post_id, -weight)
    logger.info("comment_deleted", comment_id=str(comment.id))
    return True


async def set_comment_status_by_moderator(
    session: AsyncSession, *, comment_id: uuid.UUID, moderator_id: uuid.UUID, restore: bool
) -> CommentRow:
    """Remove (``restore=False``) or restore a comment as a moderator; the caller commits.

    Remove: ``published`` or ``held`` -> ``removed`` (reason ``moderator``);
    restore: ``held`` or ``removed`` -> ``published``. ``comment_count``
    follows the delta rule (restoring a top-level comment adds back 1 plus
    its counted replies). A deleted comment or one already in the target
    state is returned unchanged; 404 ``comment_not_found`` when unknown.
    """
    locked = await _lock_with_parent(session, comment_id)
    if locked is None:
        raise CommentNotFoundError
    comment, parent = locked
    if comment.is_deleted:
        return comment
    target = ContentStatus.PUBLISHED if restore else ContentStatus.REMOVED
    if comment.status is target:
        return comment
    before = await _counted_weight(session, comment, parent)
    row = (
        await session.execute(
            sa.update(Comment)
            .where(Comment.id == comment.id)
            .values(
                status=target,
                moderation_reason=None if restore else MODERATOR_REASON,
                updated_at=sa.func.now(),
            )
            .returning(*COMMENT_COLUMNS)
            .execution_options(synchronize_session=False)
        )
    ).one()
    updated = comment_row(row)
    after = await _counted_weight(session, updated, parent)
    await _add_to_comment_count(session, comment.post_id, after - before)
    logger.info(
        "comment_moderated",
        comment_id=str(comment.id),
        moderator_id=str(moderator_id),
        change="restored" if restore else "removed",
    )
    return updated


async def release_deleted_comment(session: AsyncSession, comment_id: uuid.UUID) -> None:
    """Wipe a comment its author deleted while it was reported (idempotent; caller commits)."""
    await session.execute(
        sa.update(Comment)
        .where(
            Comment.id == comment_id,
            Comment.deleted_at.is_not(None),
            Comment.body != WIPED_BODY,
        )
        .values(body=WIPED_BODY)
        .execution_options(synchronize_session=False)
    )


# --- Lists ----------------------------------------------------------------------------------


def comment_key(view: CommentView) -> Key:
    return (view.row.created_at, view.row.id)


def _after(position: Key | None) -> list[sa.ColumnElement[bool]]:
    if position is None:
        return []
    return [
        sa.tuple_(Comment.created_at, Comment.id)
        > sa.tuple_(
            sa.literal(position[0], type_=Comment.created_at.type),
            sa.literal(position[1], type_=sa.Uuid()),
        )
    ]


def _status_filter(viewer: core_viewer.ViewerRelations) -> sa.ColumnElement[bool]:
    published = Comment.status == ContentStatus.PUBLISHED
    if viewer.user_id is None:
        return published
    return sa.or_(published, Comment.author_id == viewer.user_id)


async def _authors_allowed(
    session: AsyncSession, viewer: core_viewer.ViewerRelations, rows: list[CommentView]
) -> list[CommentView]:
    """Rows written by the viewer or by active authors in no block relation with them."""
    if not rows:
        return []
    others = {
        row.row.author_id
        for row in rows
        if not viewer.is_self(row.row.author_id) and not viewer.blocks(row.row.author_id)
    }
    active = await auth_service.active_user_ids(session, others)
    return [
        row
        for row in rows
        if viewer.is_self(row.row.author_id)
        or (row.row.author_id in active and not viewer.blocks(row.row.author_id))
    ]


async def list_comments(
    session: AsyncSession,
    viewer: core_viewer.ViewerRelations,
    post_id: uuid.UUID,
    *,
    after: Key | None,
    limit: int,
    max_rounds: int,
) -> ScanResult[CommentView]:
    """Top-level comments of a post visible to the viewer, oldest first
    (``ix_comments_post_top_level``); the caller has checked the post."""

    async def fetch(position: Key | None, count: int) -> list[CommentView]:
        rows = await session.execute(
            sa.select(*_VIEW_COLUMNS)
            .where(
                Comment.post_id == post_id,
                Comment.parent_id.is_(None),
                Comment.deleted_at.is_(None),
                _status_filter(viewer),
                *_after(position),
            )
            .order_by(Comment.created_at, Comment.id)
            .limit(count)
        )
        return [_view(row) for row in rows]

    async def keep(rows: list[CommentView]) -> list[CommentView]:
        return await _authors_allowed(session, viewer, rows)

    return await scan_page(
        after=after, limit=limit, max_rounds=max_rounds, fetch=fetch, key=comment_key, keep=keep
    )


async def list_replies(
    session: AsyncSession,
    viewer: core_viewer.ViewerRelations,
    parent_id: uuid.UUID,
    *,
    after: Key | None,
    limit: int,
    max_rounds: int,
) -> ScanResult[CommentView]:
    """Replies of a visible top-level comment, oldest first
    (``ix_comments_parent_id_created_at``); the caller has checked the parent."""

    async def fetch(position: Key | None, count: int) -> list[CommentView]:
        rows = await session.execute(
            sa.select(*_VIEW_COLUMNS)
            .where(
                Comment.parent_id == parent_id,
                Comment.deleted_at.is_(None),
                _status_filter(viewer),
                *_after(position),
            )
            .order_by(Comment.created_at, Comment.id)
            .limit(count)
        )
        return [_view(row) for row in rows]

    async def keep(rows: list[CommentView]) -> list[CommentView]:
        return await _authors_allowed(session, viewer, rows)

    return await scan_page(
        after=after, limit=limit, max_rounds=max_rounds, fetch=fetch, key=comment_key, keep=keep
    )


async def reply_counts(
    session: AsyncSession, comment_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Live published replies of each top-level comment (one ``GROUP BY``)."""
    if not comment_ids:
        return {}
    rows = await session.execute(
        sa.select(Comment.parent_id, sa.func.count())
        .where(
            uuid_in(Comment.parent_id, set(comment_ids)),
            Comment.deleted_at.is_(None),
            Comment.status == ContentStatus.PUBLISHED,
        )
        .group_by(Comment.parent_id)
    )
    return {parent_id: int(count) for parent_id, count in rows if parent_id is not None}


async def comment_view(session: AsyncSession, comment_id: uuid.UUID) -> CommentView | None:
    """One comment with its text (no visibility check)."""
    row = (await session.execute(sa.select(*_VIEW_COLUMNS).where(Comment.id == comment_id))).first()
    return _view(row) if row is not None else None
