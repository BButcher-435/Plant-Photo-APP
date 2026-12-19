"""Posts, reactions and saved items API (included into ``app.modules.social.router``).

* ``POST /posts`` (``social-post``): a note (text) or a photo post (1 to
  ``social.max_post_photos`` uploaded photos, optional caption; contract
  15.5): reuse check (an identical re-submit answers 200 with its post,
  another user's photo 404 ``media_not_found``, a used photo 409
  ``media_already_used``), each photo confirmed and processed into the
  PRIVATE bucket without EXIF or embedding, caption and photos moderated
  (``REJECT``: 422 ``content_rejected`` and the request's photos discarded;
  ``REVIEW`` or an unreachable rule: stored ``held`` with a system report),
  one transaction for the post, its photos and the counter, then the
  originals are purged (only EXIF-free derivatives remain). 201
  ``PostCardOut``.
* ``GET /posts/{post_id}`` (optional principal): 404 ``post_not_found``
  unless the post is visible to the caller.
* ``PATCH /posts/{post_id}`` (author, ``social-edit``): caption/body
  (moderated; a doubtful edit holds a published post) and visibility of
  photo and note posts. ``DELETE /posts/{post_id}`` (author,
  ``social-edit``): 204, idempotent; the content is wiped unless reported.
* ``GET /users/{user_id}/posts`` (optional principal): the user's posts the
  caller may see (404 ``user_not_found`` unless the profile is viewable).
* ``PUT|DELETE /posts/{post_id}/like``, ``PUT|DELETE /posts/{post_id}/bookmark``,
  ``PUT|DELETE|GET /species/{species_id}/bookmark`` (``social-reaction``;
  ``DELETE`` always 204, for unknown and invisible ids too).
* ``GET /me/saved`` and ``DELETE /me/saved/{bookmark_id}``: the caller's saved
  posts and species cards (placeholders for targets no longer visible).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db, violated_constraint
from app.core.enums import ContentVisibility
from app.core.errors import ContentRejectedError
from app.core.moderation import ContentModerationPipeline, ContentSurface, RuleFinding, TextSubject
from app.core.no_store import NoStoreRoute
from app.core.pagination import CursorCodecDep, CursorPage
from app.core.public_read import public_read_rate_limit
from app.core.storage import object_storage
from app.core.viewer import ViewerRelations
from app.events.publisher import schedule_relay
from app.modules.auth import service as auth_service
from app.modules.auth.dependencies import CurrentPrincipal, OptionalPrincipal
from app.modules.media import service as media_service
from app.modules.media.enums import MediaPurpose
from app.modules.media.processing import ImageRejected, ProcessedMedia, image_subject, process_media
from app.modules.social import service
from app.modules.social.api_deps import (
    EDIT_LIMITER,
    POST_LIMITER,
    REACTION_LIMITER,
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
from app.modules.social.enums import PostKind
from app.modules.social.schemas import (
    BookmarkStateOut,
    LikeStateOut,
    PostCardOut,
    PostCreate,
    PostUpdate,
    SavedItemOut,
    SavedSpeciesOut,
    SpeciesBookmarkOut,
)
from app.modules.species import service as species_service

logger = structlog.get_logger(__name__)

router = APIRouter()
public_router = APIRouter(dependencies=[Depends(public_read_rate_limit)])
me_router = APIRouter(prefix="/me", route_class=NoStoreRoute)

_POST_MEDIA_CONSTRAINT = "uq_post_media_media_id"


def _own_viewer(user_id: uuid.UUID) -> ViewerRelations:
    """The author as viewer of their own post (renders its status)."""
    return ViewerRelations(user_id=user_id)


async def _card(
    session: AsyncSession, viewer: ViewerRelations, post: service.PostRow
) -> PostCardOut:
    (card,) = await service.present_posts(session, viewer, [post])
    return card


# --- Creating posts -------------------------------------------------------------------------


async def _discard_unattached(session: AsyncSession, media_ids: Sequence[uuid.UUID]) -> None:
    """Discard the request's media nothing references, in a transaction of its own.

    Best effort (contract 15.2): a failure is logged with its type and the
    media GC discards them after ``media.orphan_grace_seconds``.
    """
    if not media_ids:
        return
    try:
        await media_service.discard_unattached_media(session, media_ids)
        await session.commit()
    except Exception as exc:
        await session.rollback()
        logger.warning("post_media_discard_failed", error_type=type(exc).__name__)


async def _purge_originals(settings: Settings, media_ids: Sequence[uuid.UUID]) -> None:
    """Delete the EXIF-bearing originals of attached photos (best effort; decision D72)."""
    for media_id in media_ids:
        try:
            await media_service.purge_original(db.sessionmaker, media_id)
        except Exception as exc:
            logger.warning("post_original_purge_failed", error_type=type(exc).__name__)


async def _process_photos(
    session: AsyncSession, settings: Settings, user_id: uuid.UUID, media_ids: Sequence[uuid.UUID]
) -> list[ProcessedMedia]:
    """Confirm and process each photo into the private bucket (one commit per photo).

    An image that can never be processed discards the confirmed photos of the
    request and answers 422 ``invalid_image``.
    """
    processed: list[ProcessedMedia] = []
    confirmed: list[uuid.UUID] = []
    for media_id in media_ids:
        await media_service.confirm_upload(
            session, media_id=media_id, owner_id=user_id, purpose=MediaPurpose.POST
        )
        confirmed.append(media_id)
        try:
            result = await process_media(
                session,
                media_id,
                visibility=ContentVisibility.PRIVATE,
                settings=settings,
                store_exif=False,
                store_embedding=False,
            )
        except ImageRejected as exc:
            await session.rollback()
            await _discard_unattached(session, confirmed)
            raise service.InvalidImageError(exc.explanation) from None
        await session.commit()
        processed.append(result)
    return processed


async def _moderate_photo_post(
    session: AsyncSession,
    pipeline: ContentModerationPipeline,
    *,
    user_id: uuid.UUID,
    caption: str | None,
    photos: Sequence[ProcessedMedia],
) -> RuleFinding | None:
    """The hold finding of the caption and the photos; ``REJECT`` discards the photos."""
    media_ids = [photo.media_id for photo in photos]
    try:
        hold = None
        if caption is not None:
            hold = await service.text_hold(
                pipeline, TextSubject(surface=ContentSurface.POST, author_id=user_id, text=caption)
            )
        for photo in photos:
            finding = await service.image_hold(
                pipeline, image_subject(photo, surface=ContentSurface.POST, author_id=user_id)
            )
            hold = hold or finding
    except ContentRejectedError:
        await _discard_unattached(session, media_ids)
        raise
    return hold


async def _create_photo_post(
    session: AsyncSession,
    *,
    settings: Settings,
    pipeline: ContentModerationPipeline,
    user_id: uuid.UUID,
    body: PostCreate,
    response: Response,
    background_tasks: BackgroundTasks,
) -> PostCardOut:
    media_ids = list(body.media_ids)
    viewer = _own_viewer(user_id)
    reused = await service.reused_photo_post(session, author_id=user_id, media_ids=media_ids)
    await session.commit()
    if reused is not None:
        response.status_code = status.HTTP_200_OK
        return await _card(session, viewer, reused)
    photos = await _process_photos(session, settings, user_id, media_ids)
    hold = await _moderate_photo_post(
        session, pipeline, user_id=user_id, caption=body.body, photos=photos
    )
    try:
        post = await service.create_post(
            session,
            author_id=user_id,
            kind=PostKind.PHOTO,
            body=body.body,
            visibility=body.content_visibility,
            media_ids=media_ids,
            hold=hold,
        )
        await session.commit()
    except (IntegrityError, media_service.MediaNotFoundError) as exc:
        if isinstance(exc, IntegrityError) and violated_constraint(exc) != _POST_MEDIA_CONSTRAINT:
            raise
        await session.rollback()
        return await _answer_lost_race(
            session, viewer=viewer, media_ids=media_ids, response=response
        )
    schedule_relay(background_tasks, settings)
    await _purge_originals(settings, media_ids)
    return await _card(session, viewer, post)


async def _answer_lost_race(
    session: AsyncSession,
    *,
    viewer: ViewerRelations,
    media_ids: Sequence[uuid.UUID],
    response: Response,
) -> PostCardOut:
    """A concurrent request attached a photo first: rerun the reuse check and answer with it.

    200 with the caller's identical post; 404 or 409 also discard the
    request's photos that nothing references (the winner's stay attached).
    """
    assert viewer.user_id is not None
    try:
        again = await service.reused_photo_post(
            session, author_id=viewer.user_id, media_ids=media_ids
        )
        if again is None:
            raise media_service.MediaNotFoundError
    except (media_service.MediaNotFoundError, service.MediaAlreadyUsedError):
        await session.rollback()
        await _discard_unattached(session, media_ids)
        raise
    await session.commit()
    response.status_code = status.HTTP_200_OK
    return await _card(session, viewer, again)


@router.post(
    "/posts",
    status_code=status.HTTP_201_CREATED,
    response_model=PostCardOut,
    responses={
        status.HTTP_200_OK: {
            "model": PostCardOut,
            "description": "An identical photo post already exists (an idempotent re-submit)",
        }
    },
)
async def create_post(
    body: PostCreate,
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    pipeline: PipelineDep,
) -> PostCardOut:
    """Create a photo or note post (see the module docstring)."""
    settings = settings_of(request)
    user_id = principal.user_id
    await limit_user(POST_LIMITER, settings.social.post_limit, user_id)
    check_text_length(body.body, settings.social.post_body_max_chars, ("body", "body"))
    kind = PostKind(body.kind)
    service.check_post_draft(
        kind=kind,
        body=body.body,
        visibility=body.content_visibility,
        media_ids=body.media_ids,
        max_photos=settings.social.max_post_photos,
    )
    if kind is PostKind.PHOTO:
        return await _create_photo_post(
            session,
            settings=settings,
            pipeline=pipeline,
            user_id=user_id,
            body=body,
            response=response,
            background_tasks=background_tasks,
        )
    assert body.body is not None  # check_post_draft: a note has a body
    hold = await service.text_hold(
        pipeline, TextSubject(surface=ContentSurface.POST, author_id=user_id, text=body.body)
    )
    post = await service.create_post(
        session,
        author_id=user_id,
        kind=PostKind.NOTE,
        body=body.body,
        visibility=body.content_visibility,
        hold=hold,
    )
    await session.commit()
    schedule_relay(background_tasks, settings)
    return await _card(session, _own_viewer(user_id), post)


# --- Reading, editing and deleting ----------------------------------------------------------


@public_router.get("/posts/{post_id}", response_model=PostCardOut)
async def get_post(
    post_id: uuid.UUID, principal: OptionalPrincipal, session: ReadSessionDep
) -> PostCardOut:
    """A post the caller may see (404 ``post_not_found`` otherwise)."""
    viewer = await service.load_viewer(session, principal.user_id if principal else None)
    post = await service.visible_post(session, viewer, post_id)
    return await _card(session, viewer, post)


@router.patch("/posts/{post_id}", response_model=PostCardOut)
async def edit_post(
    post_id: uuid.UUID,
    body: PostUpdate,
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
    pipeline: PipelineDep,
) -> PostCardOut:
    """Edit the caption/body or the visibility of the caller's post."""
    settings = settings_of(request)
    user_id = principal.user_id
    await limit_user(EDIT_LIMITER, settings.social.edit_limit, user_id)
    if not body.model_fields_set:
        raise service.EmptyUpdateError
    new_body: Any = body.body if "body" in body.model_fields_set else service.UNSET
    if isinstance(new_body, str):
        check_text_length(new_body, settings.social.post_body_max_chars, ("body", "body"))
    current = (await service.get_posts(session, [post_id])).get(post_id)
    post = service.check_post_edit(
        current, author_id=user_id, body=new_body, visibility=body.content_visibility
    )
    await session.commit()
    hold = None
    if isinstance(new_body, str) and new_body != post.body:
        hold = await service.text_hold(
            pipeline, TextSubject(surface=ContentSurface.POST, author_id=user_id, text=new_body)
        )
    updated = await service.edit_post(
        session,
        post_id=post_id,
        author_id=user_id,
        body=new_body,
        visibility=body.content_visibility,
        hold=hold,
    )
    await session.commit()
    schedule_relay(background_tasks, settings)
    return await _card(session, _own_viewer(user_id), updated)


@router.delete("/posts/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_post(
    post_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
) -> None:
    """Delete the caller's post (idempotent; 404 for another user's post)."""
    settings = settings_of(request)
    await limit_user(EDIT_LIMITER, settings.social.edit_limit, principal.user_id)
    deleted = await service.delete_post(session, post_id=post_id, author_id=principal.user_id)
    await session.commit()
    if deleted is not None:
        schedule_relay(background_tasks, settings)


@public_router.get("/users/{user_id}/posts", response_model=CursorPage[PostCardOut])
async def list_user_posts(
    user_id: uuid.UUID,
    principal: OptionalPrincipal,
    session: ReadSessionDep,
    *,
    request: Request,
    codec: CursorCodecDep,
    kind: Annotated[PostKind | None, Query(description="Only posts of this kind")] = None,
    limit: LimitParam = None,
    cursor: CursorParam = None,
) -> CursorPage[PostCardOut]:
    """The user's posts the caller may see, newest first."""
    settings = settings_of(request)
    viewer = await service.load_viewer(session, principal.user_id if principal else None)
    after = decode_cursor(codec, cursor, service.USER_POSTS_CURSOR_SCOPE)
    if not await service.profile_visible_to(session, viewer, user_id):
        raise auth_service.UserNotFoundError
    page = await service.list_user_posts(
        session,
        viewer,
        user_id,
        kind=kind,
        after=after,
        limit=page_limit(settings, limit),
        max_rounds=settings.social.list_max_rounds,
    )
    return CursorPage[PostCardOut](
        items=await service.present_posts(session, viewer, page.items),
        next_cursor=encode_cursor(codec, page.next_key, service.USER_POSTS_CURSOR_SCOPE),
    )


# --- Likes and bookmarks --------------------------------------------------------------------


@router.put("/posts/{post_id}/like", response_model=LikeStateOut)
async def like_post(
    post_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
) -> LikeStateOut:
    """Like a post the caller may interact with (idempotent)."""
    settings = settings_of(request)
    await limit_user(REACTION_LIMITER, settings.social.reaction_limit, principal.user_id)
    viewer = await service.load_viewer(session, principal.user_id)
    post = await service.visible_post(session, viewer, post_id, interact=True)
    count = await service.like_post(session, user_id=principal.user_id, post=post)
    await session.commit()
    schedule_relay(background_tasks, settings)
    return LikeStateOut(liked=True, like_count=count)


@router.delete("/posts/{post_id}/like", status_code=status.HTTP_204_NO_CONTENT)
async def unlike_post(
    post_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> None:
    """Remove the caller's like if there is one (always 204)."""
    settings = settings_of(request)
    await limit_user(REACTION_LIMITER, settings.social.reaction_limit, principal.user_id)
    await service.unlike_post(session, user_id=principal.user_id, post_id=post_id)
    await session.commit()


@router.put("/posts/{post_id}/bookmark", response_model=BookmarkStateOut)
async def bookmark_post(
    post_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> BookmarkStateOut:
    """Save a post the caller may interact with (idempotent)."""
    settings = settings_of(request)
    await limit_user(REACTION_LIMITER, settings.social.reaction_limit, principal.user_id)
    viewer = await service.load_viewer(session, principal.user_id)
    post = await service.visible_post(session, viewer, post_id, interact=True)
    count = await service.bookmark_post(session, user_id=principal.user_id, post=post)
    await session.commit()
    return BookmarkStateOut(bookmarked=True, bookmark_count=count)


@router.delete("/posts/{post_id}/bookmark", status_code=status.HTTP_204_NO_CONTENT)
async def unbookmark_post(
    post_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> None:
    """Remove the caller's bookmark of the post if there is one (always 204)."""
    settings = settings_of(request)
    await limit_user(REACTION_LIMITER, settings.social.reaction_limit, principal.user_id)
    await service.unbookmark_post(session, user_id=principal.user_id, post_id=post_id)
    await session.commit()


@router.put("/species/{species_id}/bookmark", response_model=SpeciesBookmarkOut)
async def bookmark_species(
    species_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> SpeciesBookmarkOut:
    """Save an active species card (404 ``species_not_found`` otherwise)."""
    settings = settings_of(request)
    await limit_user(REACTION_LIMITER, settings.social.reaction_limit, principal.user_id)
    brief = (await species_service.get_species_briefs(session, [species_id])).get(species_id)
    if brief is None or not brief.is_active:
        raise species_service.SpeciesNotFoundError
    await service.bookmark_species(session, user_id=principal.user_id, species_id=species_id)
    await session.commit()
    return SpeciesBookmarkOut(bookmarked=True)


@router.delete("/species/{species_id}/bookmark", status_code=status.HTTP_204_NO_CONTENT)
async def unbookmark_species(
    species_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> None:
    """Remove the caller's saved species card if there is one (always 204)."""
    settings = settings_of(request)
    await limit_user(REACTION_LIMITER, settings.social.reaction_limit, principal.user_id)
    await service.unbookmark_species(session, user_id=principal.user_id, species_id=species_id)
    await session.commit()


@router.get("/species/{species_id}/bookmark", response_model=SpeciesBookmarkOut)
async def species_bookmark_state(
    species_id: uuid.UUID, principal: CurrentPrincipal, session: ReadSessionDep
) -> SpeciesBookmarkOut:
    """Whether the caller saved the species card."""
    saved = await service.bookmarked_species_ids(session, principal.user_id, [species_id])
    return SpeciesBookmarkOut(bookmarked=species_id in saved)


# --- Saved items ----------------------------------------------------------------------------


def _species_card(
    brief: species_service.SpeciesBrief, cover: species_service.ReferenceImage | None
) -> SavedSpeciesOut:
    return SavedSpeciesOut(
        id=brief.id,
        scientific_name=brief.scientific_name,
        common_name_tr=brief.common_name_tr,
        common_name_en=brief.common_name_en,
        category_code=brief.category_code,
        is_endemic=brief.is_endemic,
        is_protected=brief.is_protected,
        cover_url=object_storage.public_url(cover.object_key) if cover is not None else None,
    )


@me_router.get("/saved", response_model=CursorPage[SavedItemOut])
async def list_saved(
    principal: CurrentPrincipal,
    session: ReadSessionDep,
    *,
    request: Request,
    codec: CursorCodecDep,
    kind: Annotated[Literal["all", "post", "species"], Query()] = "all",
    limit: LimitParam = None,
    cursor: CursorParam = None,
) -> CursorPage[SavedItemOut]:
    """The caller's saved posts and species cards, newest first."""
    settings = settings_of(request)
    after = decode_cursor(codec, cursor, service.SAVED_CURSOR_SCOPE)
    page = await service.list_saved(
        session, principal.user_id, kind=kind, after=after, limit=page_limit(settings, limit)
    )
    viewer = await service.load_viewer(session, principal.user_id)
    post_ids = {row.post_id for row in page.items if row.post_id is not None}
    posts = await service.visible_posts(session, viewer, post_ids, interact=True)
    ordered = [posts[row.post_id] for row in page.items if row.post_id in posts]
    cards = {card.post.id: card for card in await service.present_posts(session, viewer, ordered)}
    species_ids = {row.species_id for row in page.items if row.species_id is not None}
    briefs = await species_service.get_species_briefs(session, species_ids)
    active = {species_id for species_id, brief in briefs.items() if brief.is_active}
    covers = await species_service.cover_images(session, active)
    items: list[SavedItemOut] = []
    for row in page.items:
        card = cards.get(row.post_id) if row.post_id is not None else None
        species = (
            _species_card(briefs[row.species_id], covers.get(row.species_id))
            if row.species_id is not None and row.species_id in active
            else None
        )
        items.append(
            SavedItemOut(
                id=row.id,
                kind="post" if row.post_id is not None else "species",
                saved_at=row.saved_at,
                available=card is not None or species is not None,
                post=card,
                species=species,
            )
        )
    return CursorPage[SavedItemOut](
        items=items, next_cursor=encode_cursor(codec, page.next_key, service.SAVED_CURSOR_SCOPE)
    )


@me_router.delete("/saved/{bookmark_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_saved(
    bookmark_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> None:
    """Remove one of the caller's saved items (404 ``bookmark_not_found`` otherwise)."""
    settings = settings_of(request)
    await limit_user(REACTION_LIMITER, settings.social.reaction_limit, principal.user_id)
    await service.delete_saved(session, user_id=principal.user_id, bookmark_id=bookmark_id)
    await session.commit()


router.include_router(public_router)
router.include_router(me_router)
