"""Comments API (included into ``app.modules.social.router``; two levels, contract 7.5 / 15.6).

* ``GET /posts/{post_id}/comments`` (optional principal): top-level comments
  of a visible post, oldest first (404 ``post_not_found`` otherwise).
* ``GET /comments/{comment_id}/replies`` (optional principal): replies of a
  visible top-level comment (404 ``comment_not_found`` otherwise).
* ``POST /posts/{post_id}/comments`` (``social-comment``): the post must be
  interactable; a reply answers a visible top-level comment of the same post
  (422 ``invalid_parent`` for a reply to a reply). The text is moderated
  (``COMMENT``): ``REJECT`` 422 ``content_rejected``, ``REVIEW`` or an
  unreachable rule store it ``held`` (visible to its author only) with a
  system report. 201 ``CommentOut``.
* ``DELETE /comments/{comment_id}`` (the comment's or the post's author,
  ``social-edit``): 204, idempotent.

Comments of block-related or non-active authors are skipped for the viewer;
a private profile's comment on a post the viewer may see is shown (decision
D74).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence

from fastapi import APIRouter, BackgroundTasks, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.moderation import ContentSurface, TextSubject
from app.core.pagination import CursorCodecDep, CursorPage
from app.core.public_read import public_read_rate_limit
from app.core.viewer import ViewerRelations
from app.events.publisher import schedule_relay
from app.modules.auth import service as auth_service
from app.modules.auth.dependencies import CurrentPrincipal, OptionalPrincipal
from app.modules.auth.schemas import public_user_out
from app.modules.social import service
from app.modules.social.api_deps import (
    COMMENT_LIMITER,
    EDIT_LIMITER,
    CursorParam,
    LimitParam,
    PipelineDep,
    ReadSessionDep,
    SessionDep,
    check_text_length,
    decode_cursor,
    encode_cursor,
    limit_user,
    page_limit,
    settings_of,
)
from app.modules.social.schemas import CommentCreate, CommentOut

router = APIRouter()
public_router = APIRouter(dependencies=[Depends(public_read_rate_limit)])


async def _render(
    session: AsyncSession,
    viewer: ViewerRelations,
    comments: Sequence[service.CommentView],
    *,
    post_author_id: uuid.UUID,
    top_level: bool,
) -> list[CommentOut]:
    """The comments with their authors (and reply counts for top-level comments)."""
    if not comments:
        return []
    briefs = await auth_service.get_user_briefs(session, {view.row.author_id for view in comments})
    counts: Mapping[uuid.UUID, int] = (
        await service.reply_counts(session, [view.id for view in comments]) if top_level else {}
    )
    rendered: list[CommentOut] = []
    for view in comments:
        row = view.row
        own = viewer.is_self(row.author_id)
        rendered.append(
            CommentOut(
                id=row.id,
                post_id=row.post_id,
                parent_id=row.parent_id,
                author=public_user_out(briefs.get(row.author_id), viewer),
                body=view.body,
                created_at=row.created_at,
                reply_count=counts.get(row.id, 0) if top_level else None,
                status=row.status if own else None,
                can_delete=own or viewer.is_self(post_author_id),
            )
        )
    return rendered


@public_router.get("/posts/{post_id}/comments", response_model=CursorPage[CommentOut])
async def list_comments(
    post_id: uuid.UUID,
    principal: OptionalPrincipal,
    session: ReadSessionDep,
    *,
    request: Request,
    codec: CursorCodecDep,
    limit: LimitParam = None,
    cursor: CursorParam = None,
) -> CursorPage[CommentOut]:
    """Top-level comments of a post the caller may see, oldest first."""
    settings = settings_of(request)
    after = decode_cursor(codec, cursor, service.COMMENTS_CURSOR_SCOPE)
    viewer = await service.load_viewer(session, principal.user_id if principal else None)
    post = await service.visible_post(session, viewer, post_id)
    page = await service.list_comments(
        session,
        viewer,
        post.id,
        after=after,
        limit=page_limit(settings, limit),
        max_rounds=settings.social.list_max_rounds,
    )
    return CursorPage[CommentOut](
        items=await _render(
            session, viewer, page.items, post_author_id=post.author_id, top_level=True
        ),
        next_cursor=encode_cursor(codec, page.next_key, service.COMMENTS_CURSOR_SCOPE),
    )


@public_router.get("/comments/{comment_id}/replies", response_model=CursorPage[CommentOut])
async def list_replies(
    comment_id: uuid.UUID,
    principal: OptionalPrincipal,
    session: ReadSessionDep,
    *,
    request: Request,
    codec: CursorCodecDep,
    limit: LimitParam = None,
    cursor: CursorParam = None,
) -> CursorPage[CommentOut]:
    """Replies of a top-level comment the caller may see, oldest first."""
    settings = settings_of(request)
    after = decode_cursor(codec, cursor, service.REPLIES_CURSOR_SCOPE)
    viewer = await service.load_viewer(session, principal.user_id if principal else None)
    parent = (await service.visible_comments(session, viewer, [comment_id])).get(comment_id)
    if parent is None:
        raise service.CommentNotFoundError
    post_author = (await service.get_posts(session, [parent.post_id]))[parent.post_id].author_id
    page = await service.list_replies(
        session,
        viewer,
        parent.id,
        after=after,
        limit=page_limit(settings, limit),
        max_rounds=settings.social.list_max_rounds,
    )
    return CursorPage[CommentOut](
        items=await _render(
            session, viewer, page.items, post_author_id=post_author, top_level=False
        ),
        next_cursor=encode_cursor(codec, page.next_key, service.REPLIES_CURSOR_SCOPE),
    )


@router.post(
    "/posts/{post_id}/comments", status_code=status.HTTP_201_CREATED, response_model=CommentOut
)
async def create_comment(
    post_id: uuid.UUID,
    body: CommentCreate,
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
    pipeline: PipelineDep,
) -> CommentOut:
    """Comment on a post (or reply to a top-level comment) the caller may interact with."""
    settings = settings_of(request)
    user_id = principal.user_id
    await limit_user(COMMENT_LIMITER, settings.social.comment_limit, user_id)
    check_text_length(body.body, settings.social.comment_max_chars, ("body", "body"))
    viewer = await service.load_viewer(session, user_id)
    post = await service.visible_post(session, viewer, post_id, interact=True)
    if body.parent_id is not None:
        parent = (await service.visible_comments(session, viewer, [body.parent_id])).get(
            body.parent_id
        )
        if parent is None:
            raise service.CommentNotFoundError
        if parent.post_id != post.id or parent.parent_id is not None:
            raise service.InvalidParentError
    await session.commit()
    hold = await service.text_hold(
        pipeline, TextSubject(surface=ContentSurface.COMMENT, author_id=user_id, text=body.body)
    )
    comment = await service.create_comment(
        session,
        post=post,
        author_id=user_id,
        body=body.body,
        parent_id=body.parent_id,
        hold=hold,
    )
    await session.commit()
    schedule_relay(background_tasks, settings)
    (rendered,) = await _render(
        session,
        viewer,
        [service.CommentView(row=comment, body=body.body)],
        post_author_id=post.author_id,
        top_level=comment.parent_id is None,
    )
    return rendered


@router.delete("/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_comment(
    comment_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> None:
    """Delete a comment as its author or the post's author (idempotent)."""
    settings = settings_of(request)
    await limit_user(EDIT_LIMITER, settings.social.edit_limit, principal.user_id)
    await service.delete_comment(session, comment_id=comment_id, user_id=principal.user_id)
    await session.commit()


router.include_router(public_router)
