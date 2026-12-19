"""Moderator API of contests, announcements and community events (``/admin/...``).

Contests (``contest:manage``):

* ``GET /admin/contests`` (every status, newest first) and
  ``GET /admin/contests/{contest_id}``.
* ``POST /admin/contests`` - create a draft (201). Validation: slug
  ``^[a-z0-9]+(?:-[a-z0-9]+)*$`` of 3..120 characters, unique (409
  ``slug_taken``); ``ends_at`` after ``starts_at`` (422 ``invalid_schedule``);
  categories must exist (422 ``unknown_category``); the prize badge must
  exist (422 ``unknown_badge``); the region is a valid GeoJSON Polygon or
  MultiPolygon within the coordinate, vertex and area bounds (422
  ``invalid_region``); the cover is the photo of a verified, public,
  non-deleted observation (422 ``observation_not_eligible``).
* ``PATCH /admin/contests/{contest_id}`` - draft or scheduled only (409
  ``contest_locked``); the rules of a scheduled contest (window, scoring,
  categories, region, endemic flag, entry limit) are frozen once an
  observation could be an entry (409 ``contest_locked``).
* ``POST /admin/contests/{contest_id}/publish`` - draft -> scheduled (409
  ``contest_not_draft``); ``POST .../archive`` - finished and finalised ->
  archived (409 ``contest_not_finalized``). Both idempotent.

Announcements (``announcement:manage``): list, create (unpublished), update,
``publish`` (``published_at`` = now unless given; optional JSON body
``{published_at?, notify?}``: ``notify: true`` tells every active user once
per announcement, through the ``announcement.published`` event, and needs an
announcement visible now, else 422 ``invalid_schedule``), ``unpublish``,
delete. Bodies are plain text, stored and served as they are.

Community events (``event:manage``): list, read, create (draft), update,
``publish``, ``cancel``, ``complete`` (409 ``event_status_conflict`` for
other transitions), ``POST .../gallery`` ``{observation_id, caption,
position}`` and ``DELETE .../gallery/{media_id}``.

Missing permission: 403 ``permission_denied``; no token: 401. Every answer,
problem documents included, carries ``Cache-Control: no-store``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import get_db_session
from app.core.no_store import NoStoreRoute
from app.core.pagination import CursorCodecDep, CursorPage, PageRequestDep
from app.core.security import Permission
from app.events.publisher import schedule_relay
from app.modules.auth.dependencies import Principal, require_permission
from app.modules.contests import community, service
from app.modules.contests.enums import EventStatus
from app.modules.contests.models import Announcement
from app.modules.contests.router import meeting_point_out
from app.modules.contests.schemas import (
    AdminAnnouncementOut,
    AdminContestOut,
    AdminEventOut,
    AdminGalleryItemOut,
    AnnouncementCreateIn,
    AnnouncementPublishIn,
    AnnouncementUpdateIn,
    ContestCreateIn,
    ContestUpdateIn,
    EventCreateIn,
    EventUpdateIn,
    GalleryAddIn,
)
from app.modules.observations.schemas import ObservationMediaOut

admin_router = APIRouter(prefix="/admin", tags=["contests admin"], route_class=NoStoreRoute)

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
ContestManagerDep = Annotated[Principal, Depends(require_permission(Permission.CONTEST_MANAGE))]
AnnouncementManagerDep = Annotated[
    Principal, Depends(require_permission(Permission.ANNOUNCEMENT_MANAGE))
]
EventManagerDep = Annotated[Principal, Depends(require_permission(Permission.EVENT_MANAGE))]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _now() -> datetime:
    return datetime.now(UTC)


def _contest_out(view: service.AdminContest) -> AdminContestOut:
    contest = view.contest
    return AdminContestOut(
        id=contest.id,
        slug=contest.slug,
        title=contest.title,
        description=contest.description,
        rules_text=contest.rules_text,
        status=contest.status,
        scoring_rule=contest.scoring_rule,
        starts_at=contest.starts_at,
        ends_at=contest.ends_at,
        categories=list(view.categories),
        region_name=contest.region_name,
        region=view.region,
        endemic_only=contest.endemic_only,
        max_entries_per_user=contest.max_entries_per_user,
        prize_badge_id=contest.prize_badge_id,
        cover_media_id=contest.cover_media_id,
        cover_url=view.cover_url,
        finalized_at=contest.finalized_at,
        participant_count=view.participant_count,
        created_at=contest.created_at,
        updated_at=contest.updated_at,
    )


def _announcement_out(announcement: Announcement) -> AdminAnnouncementOut:
    return AdminAnnouncementOut(
        id=announcement.id,
        title=announcement.title,
        body=announcement.body,
        kind=announcement.kind,
        is_pinned=announcement.is_pinned,
        contest_id=announcement.contest_id,
        event_id=announcement.event_id,
        published_at=announcement.published_at,
        expires_at=announcement.expires_at,
        created_at=announcement.created_at,
        updated_at=announcement.updated_at,
    )


def _event_out(view: community.AdminEvent) -> AdminEventOut:
    event = view.event
    return AdminEventOut(
        id=event.id,
        slug=event.slug,
        title=event.title,
        description=event.description,
        kind=event.kind,
        status=event.status,
        starts_at=event.starts_at,
        ends_at=event.ends_at,
        location_name=event.location_name,
        meeting_point=meeting_point_out(view.meeting_point),
        contest_id=event.contest_id,
        cover_media_id=event.cover_media_id,
        cover_url=view.cover_url,
        winners_summary=service.as_mapping(event.winners_summary),
        gallery=[
            AdminGalleryItemOut(
                media_id=photo.media_id,
                caption=photo.caption,
                position=photo.position,
                media=(
                    ObservationMediaOut(
                        thumb_url=photo.urls.thumb_url, display_url=photo.urls.display_url
                    )
                    if photo.urls is not None
                    else None
                ),
            )
            for photo in view.gallery
        ],
        created_at=event.created_at,
        updated_at=event.updated_at,
    )


# --- Contests ----------------------------------------------------------------------------------


@admin_router.get("/contests", response_model=CursorPage[AdminContestOut])
async def admin_list_contests(
    _: ContestManagerDep, session: SessionDep, codec: CursorCodecDep, page: PageRequestDep
) -> CursorPage[AdminContestOut]:
    """Every contest, newest first."""
    views, next_cursor = await service.list_admin_contests(
        session, limit=page.limit, codec=codec, cursor=page.cursor
    )
    return CursorPage[AdminContestOut](
        items=[_contest_out(view) for view in views], next_cursor=next_cursor
    )


@admin_router.get("/contests/{contest_id}", response_model=AdminContestOut)
async def admin_get_contest(
    contest_id: uuid.UUID, _: ContestManagerDep, session: SessionDep
) -> AdminContestOut:
    return _contest_out(await service.get_admin_contest(session, contest_id))


@admin_router.post("/contests", response_model=AdminContestOut, status_code=status.HTTP_201_CREATED)
async def admin_create_contest(
    request: Request, body: ContestCreateIn, moderator: ContestManagerDep, session: SessionDep
) -> AdminContestOut:
    """Create a draft contest."""
    view = await service.create_contest(
        session, body, created_by_id=moderator.user_id, settings=_settings(request).contests
    )
    await session.commit()
    return _contest_out(view)


@admin_router.patch("/contests/{contest_id}", response_model=AdminContestOut)
async def admin_update_contest(
    request: Request,
    contest_id: uuid.UUID,
    body: ContestUpdateIn,
    _: ContestManagerDep,
    session: SessionDep,
) -> AdminContestOut:
    """Change a draft or scheduled contest (only the fields sent)."""
    view = await service.update_contest(
        session, contest_id, body, now=_now(), settings=_settings(request).contests
    )
    await session.commit()
    return _contest_out(view)


@admin_router.post("/contests/{contest_id}/publish", response_model=AdminContestOut)
async def admin_publish_contest(
    contest_id: uuid.UUID, _: ContestManagerDep, session: SessionDep
) -> AdminContestOut:
    """Draft -> scheduled."""
    view = await service.publish_contest(session, contest_id, now=_now())
    await session.commit()
    return _contest_out(view)


@admin_router.post("/contests/{contest_id}/archive", response_model=AdminContestOut)
async def admin_archive_contest(
    contest_id: uuid.UUID, _: ContestManagerDep, session: SessionDep
) -> AdminContestOut:
    """Finished and finalised -> archived."""
    view = await service.archive_contest(session, contest_id)
    await session.commit()
    return _contest_out(view)


# --- Announcements -----------------------------------------------------------------------------


@admin_router.get("/announcements", response_model=CursorPage[AdminAnnouncementOut])
async def admin_list_announcements(
    _: AnnouncementManagerDep, session: SessionDep, codec: CursorCodecDep, page: PageRequestDep
) -> CursorPage[AdminAnnouncementOut]:
    """Every announcement (published or not), newest first."""
    rows, next_cursor = await community.list_admin_announcements(
        session, limit=page.limit, codec=codec, cursor=page.cursor
    )
    return CursorPage[AdminAnnouncementOut](
        items=[_announcement_out(row) for row in rows], next_cursor=next_cursor
    )


@admin_router.post(
    "/announcements", response_model=AdminAnnouncementOut, status_code=status.HTTP_201_CREATED
)
async def admin_create_announcement(
    body: AnnouncementCreateIn, moderator: AnnouncementManagerDep, session: SessionDep
) -> AdminAnnouncementOut:
    """Create an unpublished announcement."""
    announcement = await community.create_announcement(
        session, body, created_by_id=moderator.user_id
    )
    await session.commit()
    return _announcement_out(announcement)


@admin_router.patch("/announcements/{announcement_id}", response_model=AdminAnnouncementOut)
async def admin_update_announcement(
    announcement_id: uuid.UUID,
    body: AnnouncementUpdateIn,
    _: AnnouncementManagerDep,
    session: SessionDep,
) -> AdminAnnouncementOut:
    announcement = await community.update_announcement(session, announcement_id, body)
    await session.commit()
    return _announcement_out(announcement)


@admin_router.post("/announcements/{announcement_id}/publish", response_model=AdminAnnouncementOut)
async def admin_publish_announcement(
    announcement_id: uuid.UUID,
    _: AnnouncementManagerDep,
    session: SessionDep,
    request: Request,
    background_tasks: BackgroundTasks,
    body: AnnouncementPublishIn | None = None,
) -> AdminAnnouncementOut:
    """Publish now, or at ``published_at``; ``notify`` tells every active user."""
    notify = body is not None and body.notify
    announcement = await community.publish_announcement(
        session,
        announcement_id,
        published_at=body.published_at if body is not None else None,
        now=_now(),
        notify=notify,
    )
    await session.commit()
    if notify:
        schedule_relay(background_tasks, _settings(request))
    return _announcement_out(announcement)


@admin_router.post(
    "/announcements/{announcement_id}/unpublish", response_model=AdminAnnouncementOut
)
async def admin_unpublish_announcement(
    announcement_id: uuid.UUID, _: AnnouncementManagerDep, session: SessionDep
) -> AdminAnnouncementOut:
    announcement = await community.unpublish_announcement(session, announcement_id)
    await session.commit()
    return _announcement_out(announcement)


@admin_router.delete("/announcements/{announcement_id}", status_code=status.HTTP_204_NO_CONTENT)
async def admin_delete_announcement(
    announcement_id: uuid.UUID, _: AnnouncementManagerDep, session: SessionDep
) -> Response:
    await community.delete_announcement(session, announcement_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Community events --------------------------------------------------------------------------


@admin_router.get("/events", response_model=CursorPage[AdminEventOut])
async def admin_list_events(
    _: EventManagerDep, session: SessionDep, codec: CursorCodecDep, page: PageRequestDep
) -> CursorPage[AdminEventOut]:
    """Every event (any status), newest first."""
    views, next_cursor = await community.list_admin_events(
        session, limit=page.limit, codec=codec, cursor=page.cursor
    )
    return CursorPage[AdminEventOut](
        items=[_event_out(view) for view in views], next_cursor=next_cursor
    )


@admin_router.get("/events/{event_id}", response_model=AdminEventOut)
async def admin_get_event(
    event_id: uuid.UUID, _: EventManagerDep, session: SessionDep
) -> AdminEventOut:
    return _event_out(await community.get_admin_event(session, event_id))


@admin_router.post("/events", response_model=AdminEventOut, status_code=status.HTTP_201_CREATED)
async def admin_create_event(
    body: EventCreateIn, moderator: EventManagerDep, session: SessionDep
) -> AdminEventOut:
    """Create a draft event."""
    view = await community.create_event(session, body, created_by_id=moderator.user_id)
    await session.commit()
    return _event_out(view)


@admin_router.patch("/events/{event_id}", response_model=AdminEventOut)
async def admin_update_event(
    event_id: uuid.UUID, body: EventUpdateIn, _: EventManagerDep, session: SessionDep
) -> AdminEventOut:
    view = await community.update_event(session, event_id, body)
    await session.commit()
    return _event_out(view)


async def _transition(
    session: AsyncSession, event_id: uuid.UUID, target: EventStatus
) -> AdminEventOut:
    view = await community.transition_event(session, event_id, target)
    await session.commit()
    return _event_out(view)


@admin_router.post("/events/{event_id}/publish", response_model=AdminEventOut)
async def admin_publish_event(
    event_id: uuid.UUID, _: EventManagerDep, session: SessionDep
) -> AdminEventOut:
    """Draft -> published."""
    return await _transition(session, event_id, EventStatus.PUBLISHED)


@admin_router.post("/events/{event_id}/cancel", response_model=AdminEventOut)
async def admin_cancel_event(
    event_id: uuid.UUID, _: EventManagerDep, session: SessionDep
) -> AdminEventOut:
    """Draft or published -> cancelled."""
    return await _transition(session, event_id, EventStatus.CANCELLED)


@admin_router.post("/events/{event_id}/complete", response_model=AdminEventOut)
async def admin_complete_event(
    event_id: uuid.UUID, _: EventManagerDep, session: SessionDep
) -> AdminEventOut:
    """Published -> completed."""
    return await _transition(session, event_id, EventStatus.COMPLETED)


@admin_router.post("/events/{event_id}/gallery", response_model=AdminEventOut)
async def admin_add_gallery_photo(
    event_id: uuid.UUID, body: GalleryAddIn, _: EventManagerDep, session: SessionDep
) -> AdminEventOut:
    """Attach the photo of a verified, public, non-deleted observation."""
    view = await community.add_gallery_photo(session, event_id, body)
    await session.commit()
    return _event_out(view)


@admin_router.delete(
    "/events/{event_id}/gallery/{media_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def admin_remove_gallery_photo(
    event_id: uuid.UUID, media_id: uuid.UUID, _: EventManagerDep, session: SessionDep
) -> Response:
    """Detach a gallery photo (idempotent)."""
    await community.remove_gallery_photo(session, event_id, media_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
