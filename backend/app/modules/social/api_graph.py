"""Profiles, follows and blocks API (included into ``app.modules.social.router``).

* ``GET /users/lookup?username=`` and ``GET /users/{user_id}`` (optional
  principal): the profile header (404 ``user_not_found`` for unknown,
  non-active or anonymised accounts and block relations; a private profile's
  header is visible, its content is not).
* ``PUT|DELETE /users/{user_id}/follow`` (``social-follow``): follow (a
  ``pending`` request for a private profile) or unfollow / cancel.
* ``GET /me/follow-requests``, ``POST /me/follow-requests/{user_id}/accept``,
  ``POST /me/follow-requests/{user_id}/decline``, ``DELETE /me/followers/{user_id}``.
* ``GET /users/{user_id}/followers`` and ``/following`` (optional principal;
  404 ``user_not_found`` unless the profile is viewable).
* ``PUT|DELETE /users/{user_id}/block`` (``social-block``) and ``GET /me/blocks``.

Every ``/me`` response carries ``Cache-Control: no-store``.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.no_store import NoStoreRoute
from app.core.pagination import CursorCodecDep, CursorPage
from app.core.public_read import public_read_rate_limit
from app.core.viewer import ViewerRelations
from app.events.publisher import schedule_relay
from app.modules.auth import service as auth_service
from app.modules.auth.dependencies import CurrentPrincipal, OptionalPrincipal
from app.modules.auth.schemas import public_user_out
from app.modules.social import service
from app.modules.social.api_deps import (
    BLOCK_LIMITER,
    FOLLOW_LIMITER,
    CursorParam,
    LimitParam,
    ReadSessionDep,
    SessionDep,
    decode_cursor,
    encode_cursor,
    limit_user,
    page_limit,
    settings_of,
)
from app.modules.social.schemas import (
    USERNAME_MAX_CHARS,
    BlockedUserOut,
    FollowRequestOut,
    FollowStateOut,
    FollowUserOut,
    ProfileOut,
)

router = APIRouter()
public_router = APIRouter(dependencies=[Depends(public_read_rate_limit)])
me_router = APIRouter(prefix="/me", route_class=NoStoreRoute)


# --- Profile header -------------------------------------------------------------------------


async def _profile(
    session: AsyncSession, viewer: ViewerRelations, user_id: uuid.UUID
) -> ProfileOut:
    view = await service.get_profile(session, viewer, user_id)
    if view is None:
        raise auth_service.UserNotFoundError
    card = view.card
    return ProfileOut(
        id=card.id,
        username=card.username,
        display_name=card.display_name,
        avatar_url=card.avatar_url,
        bio=card.bio,
        location_label=card.location_label if view.content_visible else None,
        profile_visibility=view.profile_visibility,
        follower_count=card.follower_count,
        following_count=card.following_count,
        post_count=card.post_count,
        content_visible=view.content_visible,
        is_self=view.is_self,
        viewer_follow_status=view.viewer_follow_status,
        follows_viewer=view.follows_viewer,
    )


@public_router.get("/users/lookup", response_model=ProfileOut)
async def lookup_profile(
    principal: OptionalPrincipal,
    session: ReadSessionDep,
    username: Annotated[str, Query(min_length=1, max_length=USERNAME_MAX_CHARS)],
) -> ProfileOut:
    """The profile header of the account with exactly this username (case-insensitive)."""
    viewer = await service.load_viewer(session, principal.user_id if principal else None)
    user_id = await auth_service.find_user_id_by_username(session, username)
    if user_id is None:
        raise auth_service.UserNotFoundError
    return await _profile(session, viewer, user_id)


@public_router.get("/users/{user_id}", response_model=ProfileOut)
async def get_profile(
    user_id: uuid.UUID, principal: OptionalPrincipal, session: ReadSessionDep
) -> ProfileOut:
    """The profile header of a user."""
    viewer = await service.load_viewer(session, principal.user_id if principal else None)
    return await _profile(session, viewer, user_id)


# --- Follows --------------------------------------------------------------------------------


@router.put("/users/{user_id}/follow", response_model=FollowStateOut)
async def follow(
    user_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
) -> FollowStateOut:
    """Follow a user (``pending`` until a private profile accepts); idempotent."""
    settings = settings_of(request)
    await limit_user(FOLLOW_LIMITER, settings.social.follow_limit, principal.user_id)
    result = await service.follow_user(session, follower_id=principal.user_id, followee_id=user_id)
    await session.commit()
    schedule_relay(background_tasks, settings)
    return FollowStateOut(status=result)


@router.delete("/users/{user_id}/follow", status_code=status.HTTP_204_NO_CONTENT)
async def unfollow(
    user_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> None:
    """Unfollow a user or cancel a request (idempotent)."""
    settings = settings_of(request)
    await limit_user(FOLLOW_LIMITER, settings.social.follow_limit, principal.user_id)
    await service.unfollow_user(session, follower_id=principal.user_id, followee_id=user_id)
    await session.commit()


async def _edge_users(
    session: AsyncSession, viewer: ViewerRelations, rows: list[service.EdgeRow]
) -> dict[uuid.UUID, auth_service.UserBrief]:
    return await auth_service.get_user_briefs(session, {row.user_id for row in rows})


@me_router.get("/follow-requests", response_model=CursorPage[FollowRequestOut])
async def list_follow_requests(
    principal: CurrentPrincipal,
    session: ReadSessionDep,
    *,
    request: Request,
    codec: CursorCodecDep,
    limit: LimitParam = None,
    cursor: CursorParam = None,
) -> CursorPage[FollowRequestOut]:
    """The caller's pending follow requests, newest first."""
    settings = settings_of(request)
    after = decode_cursor(codec, cursor, service.FOLLOW_REQUESTS_CURSOR_SCOPE)
    viewer = await service.load_viewer(session, principal.user_id)
    page = await service.list_follow_requests(
        session,
        viewer,
        after=after,
        limit=page_limit(settings, limit),
        max_rounds=settings.social.list_max_rounds,
    )
    briefs = await _edge_users(session, viewer, page.items)
    items = [
        FollowRequestOut(user=user, requested_at=row.since)
        for row in page.items
        if (user := public_user_out(briefs.get(row.user_id), viewer)) is not None
    ]
    return CursorPage[FollowRequestOut](
        items=items,
        next_cursor=encode_cursor(codec, page.next_key, service.FOLLOW_REQUESTS_CURSOR_SCOPE),
    )


@me_router.post("/follow-requests/{user_id}/accept", status_code=status.HTTP_204_NO_CONTENT)
async def accept_follow_request(
    user_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
) -> None:
    """Accept a pending request (404 ``follow_request_not_found`` without one)."""
    settings = settings_of(request)
    await limit_user(FOLLOW_LIMITER, settings.social.follow_limit, principal.user_id)
    await service.accept_follow_request(session, followee_id=principal.user_id, follower_id=user_id)
    await session.commit()
    schedule_relay(background_tasks, settings)


@me_router.post("/follow-requests/{user_id}/decline", status_code=status.HTTP_204_NO_CONTENT)
async def decline_follow_request(
    user_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> None:
    """Decline a pending request (404 ``follow_request_not_found`` without one)."""
    settings = settings_of(request)
    await limit_user(FOLLOW_LIMITER, settings.social.follow_limit, principal.user_id)
    await service.decline_follow_request(
        session, followee_id=principal.user_id, follower_id=user_id
    )
    await session.commit()


@me_router.delete("/followers/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_follower(
    user_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> None:
    """Remove an accepted follower (idempotent)."""
    settings = settings_of(request)
    await limit_user(FOLLOW_LIMITER, settings.social.follow_limit, principal.user_id)
    await service.remove_follower(session, followee_id=principal.user_id, follower_id=user_id)
    await session.commit()


async def _follow_page(
    session: AsyncSession,
    viewer: ViewerRelations,
    page: service.ScanResult[service.EdgeRow],
) -> list[FollowUserOut]:
    briefs = await _edge_users(session, viewer, page.items)
    statuses = (
        await service.follow_statuses(session, viewer.user_id, [row.user_id for row in page.items])
        if viewer.user_id is not None
        else {}
    )
    return [
        FollowUserOut(user=user, since=row.since, viewer_follow_status=statuses.get(row.user_id))
        for row in page.items
        if (user := public_user_out(briefs.get(row.user_id), viewer)) is not None
    ]


@public_router.get("/users/{user_id}/followers", response_model=CursorPage[FollowUserOut])
async def list_followers(
    user_id: uuid.UUID,
    principal: OptionalPrincipal,
    session: ReadSessionDep,
    *,
    request: Request,
    codec: CursorCodecDep,
    limit: LimitParam = None,
    cursor: CursorParam = None,
) -> CursorPage[FollowUserOut]:
    """The user's accepted followers (newest first) the caller may see."""
    settings = settings_of(request)
    after = decode_cursor(codec, cursor, service.FOLLOWERS_CURSOR_SCOPE)
    viewer = await service.load_viewer(session, principal.user_id if principal else None)
    if not await service.profile_visible_to(session, viewer, user_id):
        raise auth_service.UserNotFoundError
    page = await service.list_followers(
        session,
        viewer,
        user_id,
        after=after,
        limit=page_limit(settings, limit),
        max_rounds=settings.social.list_max_rounds,
    )
    return CursorPage[FollowUserOut](
        items=await _follow_page(session, viewer, page),
        next_cursor=encode_cursor(codec, page.next_key, service.FOLLOWERS_CURSOR_SCOPE),
    )


@public_router.get("/users/{user_id}/following", response_model=CursorPage[FollowUserOut])
async def list_following(
    user_id: uuid.UUID,
    principal: OptionalPrincipal,
    session: ReadSessionDep,
    *,
    request: Request,
    codec: CursorCodecDep,
    limit: LimitParam = None,
    cursor: CursorParam = None,
) -> CursorPage[FollowUserOut]:
    """The users the user follows (newest first) the caller may see."""
    settings = settings_of(request)
    after = decode_cursor(codec, cursor, service.FOLLOWING_CURSOR_SCOPE)
    viewer = await service.load_viewer(session, principal.user_id if principal else None)
    if not await service.profile_visible_to(session, viewer, user_id):
        raise auth_service.UserNotFoundError
    page = await service.list_following(
        session,
        viewer,
        user_id,
        after=after,
        limit=page_limit(settings, limit),
        max_rounds=settings.social.list_max_rounds,
    )
    return CursorPage[FollowUserOut](
        items=await _follow_page(session, viewer, page),
        next_cursor=encode_cursor(codec, page.next_key, service.FOLLOWING_CURSOR_SCOPE),
    )


# --- Blocks ---------------------------------------------------------------------------------


@router.put("/users/{user_id}/block", status_code=status.HTTP_204_NO_CONTENT)
async def block(
    user_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> None:
    """Block a user (idempotent): follow edges both ways are removed."""
    settings = settings_of(request)
    await limit_user(BLOCK_LIMITER, settings.social.block_limit, principal.user_id)
    await service.block_user(
        session,
        blocker_id=principal.user_id,
        blocked_id=user_id,
        max_blocks=settings.social.max_blocks_per_user,
    )
    await session.commit()


@router.delete("/users/{user_id}/block", status_code=status.HTTP_204_NO_CONTENT)
async def unblock(
    user_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> None:
    """Remove a block (idempotent)."""
    settings = settings_of(request)
    await limit_user(BLOCK_LIMITER, settings.social.block_limit, principal.user_id)
    await service.unblock_user(session, blocker_id=principal.user_id, blocked_id=user_id)
    await session.commit()


@me_router.get("/blocks", response_model=CursorPage[BlockedUserOut])
async def list_blocks(
    principal: CurrentPrincipal,
    session: ReadSessionDep,
    *,
    request: Request,
    codec: CursorCodecDep,
    limit: LimitParam = None,
    cursor: CursorParam = None,
) -> CursorPage[BlockedUserOut]:
    """The users the caller blocked, newest first.

    ``user`` is the blocked account's public object, ``null`` when it is not
    active or anonymised or when it blocked the caller as well.
    """
    settings = settings_of(request)
    after = decode_cursor(codec, cursor, service.BLOCKS_CURSOR_SCOPE)
    page = await service.list_blocks(
        session, principal.user_id, after=after, limit=page_limit(settings, limit)
    )
    blocked = [row.user_id for row in page.items]
    briefs = await auth_service.get_user_briefs(session, blocked)
    blocking = await service.blocked_by(session, principal.user_id, blocked)
    viewer = ViewerRelations(user_id=principal.user_id, blocked_ids=frozenset(blocking))
    items = [
        BlockedUserOut(
            user_id=row.user_id,
            user=public_user_out(briefs.get(row.user_id), viewer),
            blocked_at=row.since,
        )
        for row in page.items
    ]
    return CursorPage[BlockedUserOut](
        items=items, next_cursor=encode_cursor(codec, page.next_key, service.BLOCKS_CURSOR_SCOPE)
    )


router.include_router(public_router)
router.include_router(me_router)
