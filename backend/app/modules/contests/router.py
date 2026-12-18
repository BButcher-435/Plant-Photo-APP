"""Contests, announcements and community events API (spec 3.2).

Contests
--------
* ``GET /contests?status=active|upcoming|past`` - list tabs, not statuses:
  ``active`` (active contests) and ``upcoming`` (``scheduled`` contests) by
  start, ``past`` (``finished`` and ``archived``) newest end first; keyset
  cursor. Drafts are never listed. The page carries ``server_time`` (read
  once per request): countdowns are ``ends_at - server_time``.
* ``GET /contests/{slug}`` - details with ``server_time`` and
  ``seconds_remaining`` (to the start when upcoming, to the end when active)
  and, for an authenticated caller, ``me`` ``{joined, score, entry_count,
  rank, is_winner}``. Drafts are 404 ``contest_not_found``.
* ``POST /contests/{slug}/join`` (authenticated) - join a scheduled or
  active contest (else 409 ``contest_closed``); idempotent. The caller's
  verified public observations of the contest window that qualify become
  entries at once; later verifications enter automatically.
* ``GET /contests/{slug}/leaderboard?limit`` - the top participants (at most
  ``contests.leaderboard_max``), live until finalised; ``{items, finalized}``
  is cached for ``contests.leaderboard_cache_seconds`` per slug and limit,
  ``me`` is computed per request and never cached. ``user`` is null for
  participants who are not active, hide from leaderboards or are blocked
  either way by the caller.
* ``GET /contests/{slug}/entries/mine`` (authenticated) - the caller's
  entries with status, points and the observation card.

Announcements and community events
----------------------------------
* ``GET /announcements`` - published and unexpired; pinned first, then newest.
* ``GET /announcements/{announcement_id}`` - one published, unexpired
  announcement (deep links); 404 ``announcement_not_found`` otherwise (an
  unpublished one is indistinguishable from an unknown one). Bodies are plain
  text.
* ``GET /events?when=upcoming|past`` and ``GET /events/{slug}`` - published
  and completed events (``upcoming``: published and not ended yet;
  ``past``: completed, or published and ended); the details carry the archive
  gallery (public photos only, each with its observation and observer when
  the caller may see them) and the winners of the linked contest, rendered per
  caller.

Covers and gallery photos are public-bucket URLs, or absent / null while the
source observation is not verified, public and present. Public objects never
include a raw location: entries carry the public representation of their
observation's location.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import get_db_session
from app.core.pagination import CursorCodecDep, CursorPage, PageRequestDep
from app.core.redis import JsonCache, redis_manager
from app.modules.auth.dependencies import CurrentPrincipal, OptionalPrincipal
from app.modules.auth.schemas import PublicUserOut, public_user_out
from app.modules.contests import community, service
from app.modules.contests.models import Contest
from app.modules.contests.schemas import (
    SLUG_MAX_LENGTH,
    AnnouncementOut,
    ContestBriefOut,
    ContestDetailOut,
    ContestEntryOut,
    ContestMeOut,
    ContestOut,
    ContestPageOut,
    EntryObservationOut,
    EventBriefOut,
    EventDetailOut,
    EventOut,
    EventWinnerOut,
    EventWinnersOut,
    GalleryItemOut,
    LeaderboardItemOut,
    LeaderboardOut,
    MeetingPointOut,
    PrizeBadgeOut,
)
from app.modules.media import service as media_service
from app.modules.observations import service as observations_service
from app.modules.observations.schemas import (
    H3CellOut,
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationSpeciesOut,
)
from app.modules.social import service as social_service
from app.modules.species import service as species_service

router = APIRouter(tags=["contests"])

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
SlugPath = Annotated[str, Path(min_length=1, max_length=SLUG_MAX_LENGTH)]
LEADERBOARD_CACHE_NAMESPACE: Final = "contest-leaderboard"
MAX_LEADERBOARD_LIMIT: Final = 1000


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _now() -> datetime:
    return datetime.now(UTC)


# --- Presentation ------------------------------------------------------------------------------


def contest_brief_out(brief: service.ContestBrief | None) -> ContestBriefOut | None:
    if brief is None:
        return None
    return ContestBriefOut(id=brief.id, slug=brief.slug, title=brief.title, status=brief.status)


def _prize_out(card: service.ContestCard) -> PrizeBadgeOut | None:
    badge = card.prize_badge
    if badge is None:
        return None
    return PrizeBadgeOut(
        id=badge.id,
        code=badge.code,
        name_tr=badge.name_tr,
        name_en=badge.name_en,
        tier=badge.tier,
        icon_url=badge.icon_url,
        is_active=badge.is_active,
    )


def _contest_fields(card: service.ContestCard) -> dict[str, Any]:
    contest = card.contest
    return {
        "id": contest.id,
        "slug": contest.slug,
        "title": contest.title,
        "status": contest.status,
        "starts_at": contest.starts_at,
        "ends_at": contest.ends_at,
        "scoring_rule": contest.scoring_rule,
        "categories": list(card.categories),
        "region_name": contest.region_name,
        "endemic_only": contest.endemic_only,
        "cover_url": card.cover_url,
        "prize_badge": _prize_out(card),
        "participant_count": card.participant_count,
    }


def me_out(standing: service.ViewerStanding) -> ContestMeOut:
    return ContestMeOut(
        joined=standing.joined,
        score=standing.score,
        entry_count=standing.entry_count,
        rank=standing.rank,
        is_winner=standing.is_winner,
    )


def user_out(user: dict[str, Any] | None) -> PublicUserOut | None:
    return PublicUserOut.model_validate(user) if user is not None else None


def species_out(brief: species_service.SpeciesBrief | None) -> ObservationSpeciesOut | None:
    if brief is None:
        return None
    return ObservationSpeciesOut(
        id=brief.id,
        scientific_name=brief.scientific_name,
        common_name_tr=brief.common_name_tr,
        common_name_en=brief.common_name_en,
        category_code=brief.category_code,
        is_endemic=brief.is_endemic,
        is_protected=brief.is_protected,
        is_location_sensitive=brief.is_location_sensitive,
    )


def location_out(location: observations_service.PublicLocation) -> ObservationLocationOut:
    """The public representation (hidden: no coordinates, no cell)."""
    cell = (
        H3CellOut(h3=location.cell, resolution=location.cell_resolution)
        if location.cell is not None and location.cell_resolution is not None
        else None
    )
    return ObservationLocationOut(
        visibility=location.visibility,
        latitude=location.latitude,
        longitude=location.longitude,
        public_altitude_m=location.public_altitude_m,
        cell=cell,
    )


async def _media_out(brief: media_service.MediaBrief | None) -> ObservationMediaOut:
    if brief is None:
        return ObservationMediaOut(thumb_url=None, display_url=None)
    return ObservationMediaOut(
        thumb_url=await media_service.variant_url(brief, media_service.THUMBNAIL_VARIANT),
        display_url=await media_service.variant_url(brief, media_service.DISPLAY_VARIANT),
    )


def meeting_point_out(point: tuple[float, float] | None) -> MeetingPointOut | None:
    if point is None:
        return None
    latitude, longitude = point
    return MeetingPointOut(latitude=latitude, longitude=longitude)


def _event_fields(card: community.EventCard) -> dict[str, Any]:
    event = card.event
    return {
        "id": event.id,
        "slug": event.slug,
        "title": event.title,
        "kind": event.kind,
        "status": event.status,
        "starts_at": event.starts_at,
        "ends_at": event.ends_at,
        "location_name": event.location_name,
        "meeting_point": meeting_point_out(card.meeting_point),
        "cover_url": card.cover_url,
        "contest": contest_brief_out(card.contest),
    }


# --- Contests ----------------------------------------------------------------------------------


@router.get("/contests", response_model=ContestPageOut)
async def list_contests(
    session: SessionDep,
    codec: CursorCodecDep,
    page: PageRequestDep,
    status: Annotated[
        Literal["active", "upcoming", "past"],
        Query(
            description=(
                "A list tab, not a status: active = active contests; upcoming = scheduled "
                "contests; past = finished and archived contests"
            )
        ),
    ] = "active",
) -> ContestPageOut:
    """Public contests of one tab (never drafts) and the server's clock."""
    now = _now()
    contests, next_cursor = await service.list_contests(
        session, status, limit=page.limit, codec=codec, cursor=page.cursor
    )
    cards = await service.contest_cards(session, contests)
    return ContestPageOut(
        items=[ContestOut(**_contest_fields(card)) for card in cards],
        next_cursor=next_cursor,
        server_time=now,
    )


@router.get("/contests/{slug}", response_model=ContestDetailOut)
async def get_contest(
    slug: SlugPath, session: SessionDep, principal: OptionalPrincipal
) -> ContestDetailOut:
    """A contest's page; ``me`` for an authenticated caller."""
    now = _now()
    contest = await service.get_public_contest(session, slug)
    (card,) = await service.contest_cards(session, [contest])
    me = (
        me_out(await service.viewer_standing(session, contest, principal.user_id))
        if principal is not None
        else None
    )
    return ContestDetailOut(
        **_contest_fields(card),
        description=contest.description,
        rules_text=contest.rules_text,
        max_entries_per_user=contest.max_entries_per_user,
        server_time=now,
        seconds_remaining=service.seconds_remaining(contest, now=now),
        finalized_at=contest.finalized_at,
        me=me,
    )


@router.post("/contests/{slug}/join", response_model=ContestMeOut)
async def join_contest(
    slug: SlugPath, session: SessionDep, principal: CurrentPrincipal
) -> ContestMeOut:
    """Join a scheduled or active contest (idempotent); the caller's standing."""
    contest = await service.lock_joinable_contest(session, slug)
    await service.add_participation(session, contest.id, principal.user_id)
    await session.commit()
    await service.backfill_participant(session, contest.id, principal.user_id)
    await session.commit()
    return me_out(await service.viewer_standing(session, contest, principal.user_id))


async def _cached_leaderboard(
    session: AsyncSession, contest: Contest, *, limit: int, ttl_seconds: float
) -> dict[str, Any]:
    cache = JsonCache(
        redis_manager.client,
        key_prefix=redis_manager.key_prefix,
        namespace=LEADERBOARD_CACHE_NAMESPACE,
    )

    async def load() -> dict[str, Any]:
        return await service.load_leaderboard(session, contest, limit=limit)

    cached: dict[str, Any] = await cache.get_or_set(
        f"{contest.slug}:{limit}", load, ttl_seconds=ttl_seconds
    )
    return cached


@router.get("/contests/{slug}/leaderboard", response_model=LeaderboardOut)
async def get_leaderboard(
    request: Request,
    slug: SlugPath,
    session: SessionDep,
    principal: OptionalPrincipal,
    limit: Annotated[
        int | None,
        Query(ge=1, le=MAX_LEADERBOARD_LIMIT, description="At most contests.leaderboard_max"),
    ] = None,
) -> LeaderboardOut:
    """The top participants and the caller's standing (``me``, never cached)."""
    settings = _settings(request).contests
    effective = min(limit or settings.leaderboard_max, settings.leaderboard_max)
    contest = await service.get_public_contest(session, slug)
    shared = await _cached_leaderboard(
        session, contest, limit=effective, ttl_seconds=settings.leaderboard_cache_seconds
    )
    viewer_id = principal.user_id if principal is not None else None
    blocked = (
        {str(user_id) for user_id in await social_service.block_relations(session, viewer_id)}
        if viewer_id is not None
        else set()
    )
    items = [
        LeaderboardItemOut(
            rank=item["rank"],
            user=(
                None
                if item["user"] is None or item["user"]["id"] in blocked
                else user_out(item["user"])
            ),
            score=item["score"],
            entry_count=item["entry_count"],
            is_winner=item["is_winner"],
        )
        for item in shared["items"]
    ]
    me = (
        me_out(await service.viewer_standing(session, contest, viewer_id))
        if viewer_id is not None
        else None
    )
    return LeaderboardOut(items=items, me=me, finalized=bool(shared["finalized"]))


@router.get("/contests/{slug}/entries/mine", response_model=CursorPage[ContestEntryOut])
async def my_entries(
    slug: SlugPath,
    session: SessionDep,
    principal: CurrentPrincipal,
    codec: CursorCodecDep,
    page: PageRequestDep,
) -> CursorPage[ContestEntryOut]:
    """The caller's entries in the contest, newest first."""
    contest = await service.get_public_contest(session, slug)
    entries, next_cursor = await service.list_own_entries(
        session,
        contest.id,
        principal.user_id,
        limit=page.limit,
        codec=codec,
        cursor=page.cursor,
    )
    cards = [entry.card for entry in entries if entry.card is not None]
    species = await species_service.get_species_briefs(
        session, {card.species_id for card in cards if card.species_id is not None}
    )
    media = await media_service.get_media_briefs(session, [card.media_id for card in cards])
    items: list[ContestEntryOut] = []
    for entry in entries:
        card = entry.card
        observation = None
        if card is not None and not card.is_deleted:
            observation = EntryObservationOut(
                id=card.observation_id,
                species=species_out(species.get(card.species_id) if card.species_id else None),
                category_code=card.category_code,
                observed_at=card.observed_at,
                verified_at=card.verified_at,
                media=await _media_out(media.get(card.media_id)),
                location=location_out(card.location),
            )
        items.append(
            ContestEntryOut(
                observation_id=entry.observation_id,
                status=entry.status,
                points=entry.points,
                created_at=entry.created_at,
                observation=observation,
            )
        )
    return CursorPage[ContestEntryOut](items=items, next_cursor=next_cursor)


# --- Announcements -----------------------------------------------------------------------------


@router.get("/announcements", response_model=CursorPage[AnnouncementOut])
async def list_announcements(
    session: SessionDep, codec: CursorCodecDep, page: PageRequestDep
) -> CursorPage[AnnouncementOut]:
    """Published, unexpired announcements: pinned first, then newest."""
    cards, next_cursor = await community.list_announcements(
        session, now=_now(), limit=page.limit, codec=codec, cursor=page.cursor
    )
    return CursorPage[AnnouncementOut](
        items=[announcement_out(card) for card in cards], next_cursor=next_cursor
    )


def announcement_out(card: community.AnnouncementCard) -> AnnouncementOut:
    announcement = card.announcement
    return AnnouncementOut(
        id=announcement.id,
        title=announcement.title,
        body=announcement.body,
        kind=announcement.kind,
        is_pinned=announcement.is_pinned,
        published_at=announcement.published_at,
        expires_at=announcement.expires_at,
        contest=contest_brief_out(card.contest),
        event=(
            EventBriefOut(id=card.event.id, slug=card.event.slug, title=card.event.title)
            if card.event is not None
            else None
        ),
    )


@router.get("/announcements/{announcement_id}", response_model=AnnouncementOut)
async def get_announcement(
    announcement_id: uuid.UUID, session: SessionDep, _: OptionalPrincipal
) -> AnnouncementOut:
    """One published, unexpired announcement (deep links); else 404."""
    card = await community.get_public_announcement(session, announcement_id, now=_now())
    return announcement_out(card)


# --- Community events --------------------------------------------------------------------------


@router.get("/events", response_model=CursorPage[EventOut])
async def list_events(
    session: SessionDep,
    codec: CursorCodecDep,
    page: PageRequestDep,
    when: Annotated[
        Literal["upcoming", "past"],
        Query(
            description=(
                "A list tab, not a status: upcoming = published events that have not ended "
                "yet (by start); past = completed events and published events that ended "
                "(newest end first)"
            )
        ),
    ] = "upcoming",
) -> CursorPage[EventOut]:
    """Published and completed community events."""
    cards, next_cursor = await community.list_events(
        session, when, now=_now(), limit=page.limit, codec=codec, cursor=page.cursor
    )
    return CursorPage[EventOut](
        items=[EventOut(**_event_fields(card)) for card in cards], next_cursor=next_cursor
    )


def _winners_out(rendered: community.RenderedWinners | None) -> EventWinnersOut | None:
    if rendered is None:
        return None
    return EventWinnersOut(
        contest_id=rendered.contest_id,
        finalized_at=rendered.finalized_at,
        winners=[
            EventWinnerOut(rank=winner.rank, score=winner.score, user=user_out(winner.user))
            for winner in rendered.winners
        ],
    )


@router.get("/events/{slug}", response_model=EventDetailOut)
async def get_event(
    slug: SlugPath, session: SessionDep, principal: OptionalPrincipal
) -> EventDetailOut:
    """An event's page: gallery (public photos only) and the winners as the caller may see them."""
    viewer_id = principal.user_id if principal is not None else None
    event = await community.get_public_event(session, slug)
    (card,) = await community.event_cards(session, [event])
    gallery = [
        photo for photo in await community.gallery_of(session, event.id) if photo.urls is not None
    ]
    viewer = await social_service.load_viewer(session, viewer_id)
    observers = await social_service.viewable_authors(
        session, viewer, {photo.owner.user_id for photo in gallery if photo.owner is not None}
    )
    rendered = await community.render_winners(
        session, service.as_mapping(event.winners_summary), viewer_id=viewer_id
    )
    return EventDetailOut(
        **_event_fields(card),
        description=event.description,
        gallery=[
            GalleryItemOut(
                media=ObservationMediaOut(
                    thumb_url=photo.urls.thumb_url, display_url=photo.urls.display_url
                ),
                caption=photo.caption,
                position=photo.position,
                observation_id=photo.owner.observation_id if photo.owner is not None else None,
                observer=(
                    public_user_out(observers.get(photo.owner.user_id), viewer)
                    if photo.owner is not None
                    else None
                ),
            )
            for photo in gallery
            if photo.urls is not None
        ],
        winners_summary=_winners_out(rendered),
    )
