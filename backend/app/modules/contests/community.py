"""Announcements and community events (spec 3.2), public reads and administration.

Announcements
-------------
Public: published (``published_at`` reached) and not expired, pinned first,
then newest ``published_at``. Moderators create them unpublished, change
them, publish them (``published_at`` = now unless given; a future time
schedules them), unpublish them (``published_at`` NULL) and delete them.

Community events
----------------
Public: ``published`` and ``completed`` events; ``upcoming`` = published and
not ended yet (by ``starts_at``), ``past`` = completed, or published and
ended (newest ``ends_at`` first). Drafts and cancelled events are 404 for
everyone except moderators. An event's page carries its archive gallery
(``event_media`` in position order; photos that may no longer be shown
publicly are omitted, see :func:`app.modules.contests.service.public_media_urls`)
and the winners of its contest.

``events.winners_summary`` stores ``{"contest_id", "finalized_at",
"winners": [{"rank", "user_id", "score"}]}`` without names; it is rendered
per viewer at read time (:func:`render_winners`): a winner's user object is
shown only while the winner is active, does not hide from leaderboards and
is not blocked either way by the viewer, else ``user`` is null and the id is
not output. The summary is written when the linked contest is finalised and
when an event is linked to an already finalised contest.

Moderators create events as drafts, change them, publish (draft ->
published), cancel (draft or published -> cancelled) and complete
(published -> completed) them; each transition is idempotent and any other
is 409 ``event_status_conflict``. Gallery photos and covers are set from an
observation id: the photo of a verified, public, non-deleted observation
(else 422 ``observation_not_eligible``); no upload purpose of their own.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

import sqlalchemy as sa
from geoalchemy2.shape import from_shape, to_shape
from shapely.geometry import Point
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import violated_constraint
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.geo import SRID_WGS84
from app.core.pagination import CursorCodec, keyset_condition, paginate
from app.events.events import AnnouncementPublished
from app.events.outbox import record_event
from app.modules.contests import service as contests_service
from app.modules.contests.enums import EventStatus
from app.modules.contests.models import Announcement, CommunityEvent, EventMedia
from app.modules.contests.schemas import (
    AnnouncementCreateIn,
    AnnouncementUpdateIn,
    EventCreateIn,
    EventUpdateIn,
    GalleryAddIn,
    MeetingPointIn,
)
from app.modules.observations import service as observations_service
from app.modules.social import service as social_service

ANNOUNCEMENTS_CURSOR_SCOPE: Final = "announcements"
ADMIN_ANNOUNCEMENTS_CURSOR_SCOPE: Final = "announcements.admin"
ADMIN_EVENTS_CURSOR_SCOPE: Final = "events.admin"
EVENT_SLUG_CONSTRAINT: Final = "uq_events_slug"
PUBLIC_EVENT_STATUSES: Final = frozenset({EventStatus.PUBLISHED, EventStatus.COMPLETED})


class ListedEvents:
    """``GET /events?when=`` values."""

    UPCOMING: Final = "upcoming"
    PAST: Final = "past"


class AnnouncementNotFoundError(NotFoundError):
    default_code = "announcement_not_found"
    default_detail = "The announcement was not found."


class EventNotFoundError(NotFoundError):
    default_code = "event_not_found"
    default_detail = "The event was not found."


class EventStatusConflictError(ConflictError):
    default_code = "event_status_conflict"
    default_detail = "The event's status does not allow this change."


class UnknownContestError(ValidationError):
    default_code = "unknown_contest"
    default_detail = "The contest does not exist."


class UnknownEventError(ValidationError):
    default_code = "unknown_event"
    default_detail = "The event does not exist."


# --- Announcements: public -------------------------------------------------------------------


def _live_announcement(now: datetime) -> list[sa.ColumnElement[bool]]:
    return [
        Announcement.published_at.is_not(None),
        Announcement.published_at <= now,
        sa.or_(Announcement.expires_at.is_(None), Announcement.expires_at > now),
    ]


@dataclass(frozen=True, slots=True)
class EventBrief:
    id: uuid.UUID
    slug: str
    title: str


@dataclass(frozen=True, slots=True)
class AnnouncementCard:
    """A published announcement with the contest / event it refers to (if public)."""

    announcement: Announcement
    contest: contests_service.ContestBrief | None
    event: EventBrief | None


async def public_event_briefs(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, EventBrief]:
    """Briefs of the published or completed events among ``ids``."""
    wanted = set(ids)
    if not wanted:
        return {}
    rows = await session.execute(
        sa.select(CommunityEvent.id, CommunityEvent.slug, CommunityEvent.title).where(
            CommunityEvent.id.in_(wanted), CommunityEvent.status.in_(PUBLIC_EVENT_STATUSES)
        )
    )
    return {row.id: EventBrief(row.id, row.slug, row.title) for row in rows}


async def list_announcements(
    session: AsyncSession,
    *,
    now: datetime,
    limit: int,
    codec: CursorCodec,
    cursor: str | None = None,
) -> tuple[list[AnnouncementCard], str | None]:
    """Published, unexpired announcements: pinned first, then newest ``published_at``."""
    after = codec.decode_optional(
        cursor, scope=ANNOUNCEMENTS_CURSOR_SCOPE, types=(bool, datetime, uuid.UUID)
    )
    columns = (
        Announcement.is_pinned.expression,
        Announcement.published_at.expression,
        Announcement.id.expression,
    )
    query = sa.select(Announcement).where(*_live_announcement(now))
    if after is not None:
        query = query.where(keyset_condition(columns, after, descending=True))
    rows = (
        await session.scalars(
            query.order_by(*(column.desc() for column in columns)).limit(limit + 1)
        )
    ).all()
    page, next_cursor = paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=ANNOUNCEMENTS_CURSOR_SCOPE,
        key=lambda item: (item.is_pinned, item.published_at or now, item.id),
    )
    contests = await contests_service.get_contest_briefs(
        session, [item.contest_id for item in page if item.contest_id]
    )
    events = await public_event_briefs(session, [item.event_id for item in page if item.event_id])
    return [
        AnnouncementCard(
            announcement=item,
            contest=contests.get(item.contest_id) if item.contest_id else None,
            event=events.get(item.event_id) if item.event_id else None,
        )
        for item in page
    ], next_cursor


async def get_public_announcement(
    session: AsyncSession, announcement_id: uuid.UUID, *, now: datetime
) -> AnnouncementCard:
    """The announcement if it is published and not expired; 404
    ``announcement_not_found`` otherwise (an unpublished one is indistinguishable
    from an unknown one)."""
    announcement = await session.scalar(
        sa.select(Announcement).where(Announcement.id == announcement_id, *_live_announcement(now))
    )
    if announcement is None:
        raise AnnouncementNotFoundError
    contests = await contests_service.get_contest_briefs(
        session, [announcement.contest_id] if announcement.contest_id else []
    )
    events = await public_event_briefs(
        session, [announcement.event_id] if announcement.event_id else []
    )
    return AnnouncementCard(
        announcement=announcement,
        contest=contests.get(announcement.contest_id) if announcement.contest_id else None,
        event=events.get(announcement.event_id) if announcement.event_id else None,
    )


@dataclass(frozen=True, slots=True)
class AnnouncementRef:
    """What a notification shows of an announcement."""

    id: uuid.UUID
    title: str


async def live_announcement_refs(
    session: AsyncSession, ids: Iterable[uuid.UUID], *, now: datetime
) -> dict[uuid.UUID, AnnouncementRef]:
    """Id and title of the published, unexpired announcements among ``ids``."""
    wanted = set(ids)
    if not wanted:
        return {}
    rows = await session.execute(
        sa.select(Announcement.id, Announcement.title).where(
            Announcement.id.in_(wanted), *_live_announcement(now)
        )
    )
    return {row.id: AnnouncementRef(id=row.id, title=row.title) for row in rows}


async def is_live_announcement(
    session: AsyncSession, announcement_id: uuid.UUID, *, now: datetime
) -> bool:
    """Whether the announcement is published and not expired at ``now``."""
    found = await session.scalar(
        sa.select(sa.literal(True)).where(
            Announcement.id == announcement_id, *_live_announcement(now)
        )
    )
    return bool(found)


# --- Announcements: administration -------------------------------------------------------------


async def list_admin_announcements(
    session: AsyncSession, *, limit: int, codec: CursorCodec, cursor: str | None = None
) -> tuple[list[Announcement], str | None]:
    """Every announcement, newest first (keyset on created_at, id)."""
    after = codec.decode_optional(
        cursor, scope=ADMIN_ANNOUNCEMENTS_CURSOR_SCOPE, types=(datetime, uuid.UUID)
    )
    query = sa.select(Announcement)
    if after is not None:
        query = query.where(
            keyset_condition(
                (Announcement.created_at.expression, Announcement.id.expression),
                after,
                descending=True,
            )
        )
    rows = (
        await session.scalars(
            query.order_by(Announcement.created_at.desc(), Announcement.id.desc()).limit(limit + 1)
        )
    ).all()
    return paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=ADMIN_ANNOUNCEMENTS_CURSOR_SCOPE,
        key=lambda item: (item.created_at, item.id),
    )


async def _check_references(
    session: AsyncSession, *, contest_id: uuid.UUID | None, event_id: uuid.UUID | None
) -> None:
    if contest_id is not None and not await contests_service.contest_exists(session, contest_id):
        raise UnknownContestError
    if event_id is not None and not await session.scalar(
        sa.select(sa.literal(True)).where(CommunityEvent.id == event_id)
    ):
        raise UnknownEventError


def _check_expiry(announcement: Announcement) -> None:
    if (
        announcement.expires_at is not None
        and announcement.published_at is not None
        and announcement.expires_at <= announcement.published_at
    ):
        msg = "expires_at must be after published_at."
        raise contests_service.InvalidScheduleError(msg)


async def create_announcement(
    session: AsyncSession, data: AnnouncementCreateIn, *, created_by_id: uuid.UUID
) -> Announcement:
    await _check_references(session, contest_id=data.contest_id, event_id=data.event_id)
    announcement = Announcement(
        title=data.title,
        body=data.body,
        kind=data.kind,
        is_pinned=data.is_pinned,
        contest_id=data.contest_id,
        event_id=data.event_id,
        expires_at=data.expires_at,
        created_by_id=created_by_id,
    )
    session.add(announcement)
    await session.flush()
    await session.refresh(announcement)
    return announcement


async def _lock_announcement(session: AsyncSession, announcement_id: uuid.UUID) -> Announcement:
    announcement = await session.scalar(
        sa.select(Announcement)
        .where(Announcement.id == announcement_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if announcement is None:
        raise AnnouncementNotFoundError
    return announcement


async def _saved(session: AsyncSession, announcement: Announcement) -> Announcement:
    _check_expiry(announcement)
    await session.flush()
    await session.refresh(announcement)
    return announcement


async def update_announcement(
    session: AsyncSession, announcement_id: uuid.UUID, data: AnnouncementUpdateIn
) -> Announcement:
    announcement = await _lock_announcement(session, announcement_id)
    sent = data.model_fields_set
    await _check_references(
        session,
        contest_id=data.contest_id if "contest_id" in sent else None,
        event_id=data.event_id if "event_id" in sent else None,
    )
    for name in ("title", "body", "kind", "is_pinned", "contest_id", "event_id", "expires_at"):
        if name in sent:
            setattr(announcement, name, getattr(data, name))
    return await _saved(session, announcement)


async def publish_announcement(
    session: AsyncSession,
    announcement_id: uuid.UUID,
    *,
    published_at: datetime | None,
    now: datetime,
    notify: bool = False,
) -> Announcement:
    """Publish the announcement now, or at ``published_at``.

    ``notify`` records ``announcement.published`` (in the caller's transaction):
    the notifications consumer tells every active user once per announcement
    (deduplicated, whatever the number of publications). It needs an
    announcement that is visible at ``now``: a future ``published_at`` or an
    expiry already passed is 422 ``invalid_schedule``.
    """
    announcement = await _lock_announcement(session, announcement_id)
    announcement.published_at = published_at or now
    saved = await _saved(session, announcement)
    if notify:
        live = saved.published_at is not None and saved.published_at <= now
        if not live or (saved.expires_at is not None and saved.expires_at <= now):
            msg = "notify needs an announcement that is published and not expired now."
            raise contests_service.InvalidScheduleError(msg)
        record_event(session, AnnouncementPublished(announcement_id=saved.id))
    return saved


async def unpublish_announcement(session: AsyncSession, announcement_id: uuid.UUID) -> Announcement:
    announcement = await _lock_announcement(session, announcement_id)
    announcement.published_at = None
    return await _saved(session, announcement)


async def delete_announcement(session: AsyncSession, announcement_id: uuid.UUID) -> None:
    deleted = await session.execute(
        sa.delete(Announcement).where(Announcement.id == announcement_id).returning(Announcement.id)
    )
    if deleted.first() is None:
        raise AnnouncementNotFoundError


# --- Events: public ----------------------------------------------------------------------------


def _event_listing(when: str, now: datetime) -> tuple[list[sa.ColumnElement[bool]], bool, Any]:
    if when == ListedEvents.UPCOMING:
        return (
            [CommunityEvent.status == EventStatus.PUBLISHED, CommunityEvent.ends_at > now],
            False,
            CommunityEvent.starts_at,
        )
    if when == ListedEvents.PAST:
        return (
            [
                sa.or_(
                    CommunityEvent.status == EventStatus.COMPLETED,
                    sa.and_(
                        CommunityEvent.status == EventStatus.PUBLISHED,
                        CommunityEvent.ends_at <= now,
                    ),
                )
            ],
            True,
            CommunityEvent.ends_at,
        )
    msg = f"unknown event listing {when!r}"
    raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class EventCard:
    """An event as listings show it."""

    event: CommunityEvent
    meeting_point: tuple[float, float] | None
    cover_url: str | None
    contest: contests_service.ContestBrief | None


def meeting_point_of(event: CommunityEvent) -> tuple[float, float] | None:
    """``(latitude, longitude)`` of the event's meeting point."""
    if event.location is None:
        return None
    point = to_shape(event.location)
    return float(point.y), float(point.x)


async def event_cards(session: AsyncSession, events: Sequence[CommunityEvent]) -> list[EventCard]:
    covers = await contests_service.public_media_urls(
        session, [event.cover_media_id for event in events if event.cover_media_id]
    )
    contests = await contests_service.get_contest_briefs(
        session, [event.contest_id for event in events if event.contest_id]
    )
    cards: list[EventCard] = []
    for event in events:
        cover = covers.get(event.cover_media_id) if event.cover_media_id else None
        cards.append(
            EventCard(
                event=event,
                meeting_point=meeting_point_of(event),
                cover_url=cover.display_url if cover is not None else None,
                contest=contests.get(event.contest_id) if event.contest_id else None,
            )
        )
    return cards


async def list_events(
    session: AsyncSession,
    when: str,
    *,
    now: datetime,
    limit: int,
    codec: CursorCodec,
    cursor: str | None = None,
) -> tuple[list[EventCard], str | None]:
    """Upcoming events by ``starts_at`` ascending or past ones by ``ends_at`` descending."""
    filters, descending, sort_column = _event_listing(when, now)
    scope = f"events.{when}"
    after = codec.decode_optional(cursor, scope=scope, types=(datetime, uuid.UUID))
    query = sa.select(CommunityEvent).where(*filters)
    if after is not None:
        query = query.where(
            keyset_condition(
                (sort_column, CommunityEvent.id.expression), after, descending=descending
            )
        )
    order = (
        (sort_column.desc(), CommunityEvent.id.desc())
        if descending
        else (sort_column, CommunityEvent.id)
    )
    rows = (await session.scalars(query.order_by(*order).limit(limit + 1))).all()
    page, next_cursor = paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=scope,
        key=lambda event: (event.ends_at if descending else event.starts_at, event.id),
    )
    return await event_cards(session, page), next_cursor


@dataclass(frozen=True, slots=True)
class GalleryPhoto:
    """A gallery photo: ``urls`` is ``None`` for a photo that may not be shown
    publicly; ``owner`` is the verified, public, live observation it is the photo
    of (``None`` otherwise)."""

    media_id: uuid.UUID
    caption: str | None
    position: int
    urls: contests_service.PublicMediaUrls | None
    owner: observations_service.PublicPhotoOwner | None = None


async def gallery_of(session: AsyncSession, event_id: uuid.UUID) -> list[GalleryPhoto]:
    """Every gallery photo of the event in position order, with its public URLs and
    the observation it belongs to (one batched lookup each)."""
    rows = (
        await session.scalars(
            sa.select(EventMedia)
            .where(EventMedia.event_id == event_id)
            .order_by(EventMedia.position, EventMedia.media_id)
        )
    ).all()
    media_ids = [row.media_id for row in rows]
    urls = await contests_service.public_media_urls(session, media_ids)
    owners = await observations_service.public_photo_owners(session, media_ids)
    return [
        GalleryPhoto(
            media_id=row.media_id,
            caption=row.caption,
            position=row.position,
            urls=urls.get(row.media_id),
            owner=owners.get(row.media_id),
        )
        for row in rows
    ]


@dataclass(frozen=True, slots=True)
class WinnerView:
    rank: int
    score: float
    # The public user object, or None when the winner may not be named.
    user: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class RenderedWinners:
    contest_id: uuid.UUID
    finalized_at: datetime
    winners: list[WinnerView]


@dataclass(frozen=True, slots=True)
class _StoredWinner:
    rank: int
    user_id: uuid.UUID
    score: float


def _stored_winners(summary: Mapping[str, Any]) -> tuple[uuid.UUID, datetime, list[_StoredWinner]]:
    """Parse a stored summary; :class:`ValueError` (or ``KeyError``/``TypeError``)
    for a malformed one."""
    winners = [
        _StoredWinner(
            rank=int(item["rank"]),
            user_id=uuid.UUID(str(item["user_id"])),
            score=float(item["score"]),
        )
        for item in summary["winners"]
    ]
    finalized_at = datetime.fromisoformat(str(summary["finalized_at"]))
    return uuid.UUID(str(summary["contest_id"])), finalized_at, winners


async def render_winners(
    session: AsyncSession, summary: Mapping[str, Any], *, viewer_id: uuid.UUID | None
) -> RenderedWinners | None:
    """The winners summary as ``viewer_id`` may see it (module docstring); ``None``
    when the event has no (well-formed) summary."""
    if not summary:
        return None
    try:
        contest_id, finalized_at, stored = _stored_winners(summary)
    except (KeyError, TypeError, ValueError):
        return None
    shown = await contests_service.shown_users(session, [winner.user_id for winner in stored])
    blocked = (
        await social_service.block_relations(session, viewer_id) if viewer_id is not None else set()
    )
    return RenderedWinners(
        contest_id=contest_id,
        finalized_at=finalized_at,
        winners=[
            WinnerView(
                rank=winner.rank,
                score=winner.score,
                user=None if winner.user_id in blocked else shown.get(winner.user_id),
            )
            for winner in stored
        ],
    )


async def get_public_event(session: AsyncSession, slug: str) -> CommunityEvent:
    """The published or completed event with ``slug``; 404 ``event_not_found`` otherwise."""
    event = await session.scalar(
        sa.select(CommunityEvent).where(
            CommunityEvent.slug == slug, CommunityEvent.status.in_(PUBLIC_EVENT_STATUSES)
        )
    )
    if event is None:
        raise EventNotFoundError
    return event


# --- Events: administration --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AdminEvent:
    event: CommunityEvent
    meeting_point: tuple[float, float] | None
    cover_url: str | None
    gallery: list[GalleryPhoto]


async def _admin_event(session: AsyncSession, event: CommunityEvent) -> AdminEvent:
    covers = await contests_service.public_media_urls(
        session, [event.cover_media_id] if event.cover_media_id else []
    )
    cover = covers.get(event.cover_media_id) if event.cover_media_id else None
    return AdminEvent(
        event=event,
        meeting_point=meeting_point_of(event),
        cover_url=cover.display_url if cover is not None else None,
        gallery=await gallery_of(session, event.id),
    )


async def list_admin_events(
    session: AsyncSession, *, limit: int, codec: CursorCodec, cursor: str | None = None
) -> tuple[list[AdminEvent], str | None]:
    """Every event (any status), newest first (keyset on created_at, id)."""
    after = codec.decode_optional(
        cursor, scope=ADMIN_EVENTS_CURSOR_SCOPE, types=(datetime, uuid.UUID)
    )
    query = sa.select(CommunityEvent)
    if after is not None:
        query = query.where(
            keyset_condition(
                (CommunityEvent.created_at.expression, CommunityEvent.id.expression),
                after,
                descending=True,
            )
        )
    rows = (
        await session.scalars(
            query.order_by(CommunityEvent.created_at.desc(), CommunityEvent.id.desc()).limit(
                limit + 1
            )
        )
    ).all()
    page, next_cursor = paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=ADMIN_EVENTS_CURSOR_SCOPE,
        key=lambda event: (event.created_at, event.id),
    )
    return [await _admin_event(session, event) for event in page], next_cursor


async def get_admin_event(session: AsyncSession, event_id: uuid.UUID) -> AdminEvent:
    event = await session.scalar(
        sa.select(CommunityEvent)
        .where(CommunityEvent.id == event_id)
        .execution_options(populate_existing=True)
    )
    if event is None:
        raise EventNotFoundError
    return await _admin_event(session, event)


def _point(meeting_point: MeetingPointIn | None) -> Any:
    if meeting_point is None:
        return None
    return from_shape(
        Point(meeting_point.longitude, meeting_point.latitude), srid=SRID_WGS84, extended=True
    )


def _check_event_schedule(starts_at: datetime, ends_at: datetime) -> None:
    if ends_at < starts_at:
        msg = "The end must not be before the start."
        raise contests_service.InvalidScheduleError(msg)


async def _flush_event(session: AsyncSession) -> None:
    try:
        await session.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == EVENT_SLUG_CONSTRAINT:
            raise contests_service.SlugTakenError from None
        raise


async def create_event(
    session: AsyncSession, data: EventCreateIn, *, created_by_id: uuid.UUID
) -> AdminEvent:
    _check_event_schedule(data.starts_at, data.ends_at)
    await _check_references(session, contest_id=data.contest_id, event_id=None)
    cover = (
        await contests_service.eligible_cover_media(session, data.cover_observation_id)
        if data.cover_observation_id is not None
        else None
    )
    if await session.scalar(sa.select(sa.literal(True)).where(CommunityEvent.slug == data.slug)):
        raise contests_service.SlugTakenError
    event = CommunityEvent(
        slug=data.slug,
        title=data.title,
        description=data.description,
        kind=data.kind,
        status=EventStatus.DRAFT,
        starts_at=data.starts_at,
        ends_at=data.ends_at,
        location_name=data.location_name,
        location=_point(data.meeting_point),
        contest_id=data.contest_id,
        cover_media_id=cover,
        winners_summary=await contests_service.summary_for_link(session, data.contest_id),
        created_by_id=created_by_id,
    )
    session.add(event)
    await _flush_event(session)
    return await get_admin_event(session, event.id)


async def _lock_event(session: AsyncSession, event_id: uuid.UUID) -> CommunityEvent:
    event = await session.scalar(
        sa.select(CommunityEvent)
        .where(CommunityEvent.id == event_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if event is None:
        raise EventNotFoundError
    return event


async def update_event(
    session: AsyncSession, event_id: uuid.UUID, data: EventUpdateIn
) -> AdminEvent:
    event = await _lock_event(session, event_id)
    sent = data.model_fields_set
    starts_at = data.starts_at if "starts_at" in sent and data.starts_at else event.starts_at
    ends_at = data.ends_at if "ends_at" in sent and data.ends_at else event.ends_at
    _check_event_schedule(starts_at, ends_at)
    event.starts_at, event.ends_at = starts_at, ends_at
    for name in ("title", "description", "kind", "location_name"):
        if name in sent:
            setattr(event, name, getattr(data, name))
    if "meeting_point" in sent:
        event.location = _point(data.meeting_point)
    if "contest_id" in sent and data.contest_id != event.contest_id:
        await _check_references(session, contest_id=data.contest_id, event_id=None)
        event.contest_id = data.contest_id
        event.winners_summary = await contests_service.summary_for_link(session, data.contest_id)
    if "cover_observation_id" in sent:
        event.cover_media_id = (
            await contests_service.eligible_cover_media(session, data.cover_observation_id)
            if data.cover_observation_id is not None
            else None
        )
    await session.flush()
    return await get_admin_event(session, event.id)


# Allowed transitions: target status -> statuses it may come from.
_TRANSITIONS: Final[Mapping[EventStatus, frozenset[EventStatus]]] = {
    EventStatus.PUBLISHED: frozenset({EventStatus.DRAFT}),
    EventStatus.CANCELLED: frozenset({EventStatus.DRAFT, EventStatus.PUBLISHED}),
    EventStatus.COMPLETED: frozenset({EventStatus.PUBLISHED}),
}


async def transition_event(
    session: AsyncSession, event_id: uuid.UUID, target: EventStatus
) -> AdminEvent:
    """Move the event to ``target`` (publish, cancel, complete); idempotent; 409
    ``event_status_conflict`` for a transition not in :data:`_TRANSITIONS`."""
    event = await _lock_event(session, event_id)
    if event.status is not target:
        if event.status not in _TRANSITIONS[target]:
            raise EventStatusConflictError
        event.status = target
        await session.flush()
    return await get_admin_event(session, event.id)


async def add_gallery_photo(
    session: AsyncSession, event_id: uuid.UUID, data: GalleryAddIn
) -> AdminEvent:
    """Attach (or re-caption and move) the photo of an eligible observation."""
    event = await _lock_event(session, event_id)
    media_id = await contests_service.eligible_cover_media(session, data.observation_id)
    await session.execute(
        pg_insert(EventMedia)
        .values(event_id=event.id, media_id=media_id, caption=data.caption, position=data.position)
        .on_conflict_do_update(
            index_elements=[EventMedia.event_id, EventMedia.media_id],
            set_={"caption": data.caption, "position": data.position},
        )
    )
    return await get_admin_event(session, event.id)


async def remove_gallery_photo(
    session: AsyncSession, event_id: uuid.UUID, media_id: uuid.UUID
) -> None:
    """Detach a gallery photo (idempotent); 404 ``event_not_found`` for an unknown event."""
    event = await _lock_event(session, event_id)
    await session.execute(
        sa.delete(EventMedia).where(
            EventMedia.event_id == event.id, EventMedia.media_id == media_id
        )
    )


async def store_winners_summary(
    session: AsyncSession, contest_id: uuid.UUID, summary: Mapping[str, Any]
) -> int:
    """Write ``summary`` to every event linked to the contest; returns how many."""
    result = await session.execute(
        sa.update(CommunityEvent)
        .where(CommunityEvent.contest_id == contest_id)
        .values(winners_summary=dict(summary))
        .returning(CommunityEvent.id)
    )
    return len(result.all())
