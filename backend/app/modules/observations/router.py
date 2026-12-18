"""Observations API (``/api/v1/observations``).

* ``POST /observations`` - submit an observation for an uploaded photo
  (permission ``observation:submit``; limiter ``observation-write``, checked
  before any database or storage work). A non-empty ``note`` passes content
  moderation (surface ``observation_note``) before the upload is confirmed:
  a refused note is 422 ``content_rejected`` and nothing is stored (the
  upload stays unconfirmed); an unreachable moderation rule is 503
  ``moderation_unavailable``. The photo's upload is confirmed, the
  observation is stored as ``pending`` together with an
  ``observation.submitted`` outbox event in one transaction, and the answer
  is **202** with the observation and a ``Location`` header; verification
  runs in the background. Idempotent per ``media_id``: submitting the same
  upload again answers 202 with the existing observation and records no new
  event; another user's upload is 404 ``media_not_found``.
* ``GET /observations/mine`` - the caller's observations (not deleted),
  newest first, optionally filtered by ``status``; keyset cursor.
* ``GET /observations/{id}`` - one observation. Anonymous callers are
  allowed (a present but invalid token is still 401). The observer sees it
  in any status; everyone else only when it is ``verified``, the observer is
  not block-related to them and it is ``public``, or ``followers`` and they
  are an accepted follower of an active observer. Otherwise 404. The
  ``user`` object is shown only when the observer is active and the caller
  may view the observer's profile.
* ``PATCH /observations/{id}`` - the observer changes its content
  visibility and/or requested location visibility (limiter
  ``observation-write``). The location is re-generalised from the raw point
  (a sensitive observation asked to be exact stays generalised); a change
  records ``observation.visibility_changed`` and, when the photo's bucket
  changes, moves the derivatives after the commit. Another user's or a
  deleted observation is 404 ``observation_not_found``. 200 with the
  observation (owner view).
* ``DELETE /observations/{id}`` - the observer soft-deletes it (records
  ``observation.deleted``) and its photo derivatives become private; 204,
  also when it was already deleted.

:data:`species_observations_router` (mounted next to the species API; the
species module does not import observations):

* ``GET /species/{species_id}/observations?cursor&limit`` - the species'
  verified observations the caller may read (the detail's rule: public,
  followers-only for accepted followers, the caller's own; never a
  block-related or non-active observer), newest verification first, keyset
  cursor, ``limit`` 1..50 (default 20). Anonymous callers are allowed; the
  map read limit applies (``map-read``). ``location`` is the detail's public
  representation, but ``null`` for a location-sensitive species and a hidden
  location; ``observer`` follows the detail's ``user`` rule. 404
  ``species_not_found`` for an unknown or retired species.

Responses never contain the raw point, the GPS altitude, EXIF or an original
upload key, not even for the observer (see
:func:`app.modules.observations.service.public_location`).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Final

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db, get_db_session, get_read_db_session
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.limits import enforce_user_limit
from app.core.moderation import (
    ContentModerationPipeline,
    ContentSurface,
    TextSubject,
    get_moderation_pipeline,
    require_allowed_text,
)
from app.core.pagination import (
    DEFAULT_PAGE_LIMIT,
    MAX_CURSOR_LENGTH,
    CursorCodecDep,
    CursorPage,
    PageRequestDep,
)
from app.core.public_read import map_read_rate_limit
from app.core.security import Permission
from app.core.viewer import ViewerRelations
from app.events.publisher import schedule_relay
from app.modules.auth import service as auth_service
from app.modules.auth.dependencies import (
    CurrentPrincipal,
    OptionalPrincipal,
    Principal,
    require_permission,
)
from app.modules.auth.schemas import public_user_out
from app.modules.media import service as media_service
from app.modules.media.enums import MediaPurpose
from app.modules.observations import service
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from app.modules.observations.schemas import (
    H3CellOut,
    ObservationCardOut,
    ObservationCreate,
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationOut,
    ObservationSpeciesOut,
    ObservationUserOut,
    ObservationVisibilityUpdate,
)
from app.modules.settings import service as settings_service
from app.modules.social import service as social_service
from app.modules.species import service as species_service

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/observations", tags=["observations"])
species_observations_router = APIRouter(
    tags=["observations"], dependencies=[Depends(map_read_rate_limit)]
)

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
# Read-only routes: no BEGIN/ROLLBACK round trips (app.core.db.get_read_db_session).
ReadSessionDep = Annotated[AsyncSession, Depends(get_read_db_session)]
SubmitterDep = Annotated[Principal, Depends(require_permission(Permission.OBSERVATION_SUBMIT))]
PipelineDep = Annotated[ContentModerationPipeline, Depends(get_moderation_pipeline)]

GET_OBSERVATION_ROUTE = "get_observation"
# Page size of the species observation list.
SPECIES_PAGE_MAX: Final = 50
# Shared by POST and PATCH /observations; DELETE is never limited.
WRITE_LIMITER = "observation-write"


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


# --- Presentation ---------------------------------------------------------------


def _species_out(brief: species_service.SpeciesBrief | None) -> ObservationSpeciesOut | None:
    return _species_body(brief) if brief is not None else None


def _species_body(brief: species_service.SpeciesBrief) -> ObservationSpeciesOut:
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


def _location_out(observation: Observation) -> ObservationLocationOut:
    return _public_location_out(service.public_location(observation))


def _public_location_out(location: service.PublicLocation) -> ObservationLocationOut:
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


async def _visible_observers(
    session: AsyncSession, owner_ids: set[uuid.UUID], viewer: ViewerRelations
) -> dict[uuid.UUID, ObservationUserOut]:
    """The observer objects ``viewer`` may see: active owners whose profile is viewable.

    The ``can_view_profile`` rule in batch: the viewer, or an active owner not
    block-related to the viewer whose profile is public or followed by them.
    """
    briefs = await auth_service.get_user_briefs(session, owner_ids)
    restricted = await settings_service.restricted_profile_ids(
        session, {owner_id for owner_id, brief in briefs.items() if brief.is_active}
    )
    users: dict[uuid.UUID, ObservationUserOut] = {}
    for owner_id, brief in briefs.items():
        if not brief.is_active or brief.username is None:
            continue
        if not viewer.is_self(owner_id) and (
            viewer.blocks(owner_id) or (owner_id in restricted and not viewer.follows(owner_id))
        ):
            continue
        users[owner_id] = ObservationUserOut(
            id=owner_id,
            username=brief.username,
            display_name=brief.display_name,
            avatar_url=brief.avatar_url,
        )
    return users


async def _present(
    session: AsyncSession, observations: Sequence[Observation], *, viewer: ViewerRelations
) -> list[ObservationOut]:
    """Response bodies of ``observations`` (which ``viewer`` may see)."""
    users = await _visible_observers(
        session, {observation.user_id for observation in observations}, viewer
    )
    species_ids = {
        species_id
        for observation in observations
        for species_id in (observation.species_id, observation.user_suggested_species_id)
        if species_id is not None
    }
    species = await species_service.get_species_briefs(session, species_ids)
    media = await media_service.get_media_briefs(
        session, [observation.media_id for observation in observations]
    )
    bodies = []
    for observation in observations:
        is_owner = viewer.is_self(observation.user_id)
        bodies.append(
            ObservationOut(
                id=observation.id,
                user=users.get(observation.user_id),
                status=observation.status,
                category_code=observation.category_code,
                species=_species_out(
                    species.get(observation.species_id) if observation.species_id else None
                ),
                suggested_species=_species_out(
                    species.get(observation.user_suggested_species_id)
                    if observation.user_suggested_species_id
                    else None
                ),
                confidence_score=observation.confidence_score,
                rejection_reason=observation.rejection_reason,
                verification_method=observation.verification_method,
                verified_at=observation.verified_at,
                observed_at=observation.observed_at,
                created_at=observation.created_at,
                visibility=observation.visibility,
                note=observation.note,
                media=await _media_out(media.get(observation.media_id)),
                location=_location_out(observation),
                requested_location_visibility=(
                    observation.requested_location_visibility if is_owner else None
                ),
            )
        )
    return bodies


async def _present_one(
    session: AsyncSession, observation: Observation, *, viewer: ViewerRelations
) -> ObservationOut:
    (body,) = await _present(session, [observation], viewer=viewer)
    return body


def _owner_view(user_id: uuid.UUID) -> ViewerRelations:
    """The observer looking at their own observations (no relations needed)."""
    return ViewerRelations(user_id=user_id)


def _accepted(request: Request, response: Response, observation: Observation) -> None:
    response.status_code = status.HTTP_202_ACCEPTED
    response.headers["Location"] = str(
        request.url_for(GET_OBSERVATION_ROUTE, observation_id=str(observation.id))
    )


# --- Routes ---------------------------------------------------------------------


async def _existing_submission(
    session: AsyncSession, media_id: uuid.UUID, *, user_id: uuid.UUID
) -> Observation | None:
    """The caller's observation of ``media_id`` (a repeated submission), if any.

    Another user's upload is 404 ``media_not_found`` (as ``confirm_upload``
    would answer); the upload of a deleted observation is 409
    ``media_already_used``.
    """
    existing = await service.find_by_media(session, media_id)
    if existing is None:
        return None
    if existing.user_id != user_id:
        raise media_service.MediaNotFoundError
    if existing.deleted_at is not None:
        raise service.MediaAlreadyUsedError
    return existing


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ObservationOut,
    responses={status.HTTP_202_ACCEPTED: {"description": "Stored as pending; verifying"}},
)
async def submit_observation(
    body: ObservationCreate,
    principal: SubmitterDep,
    session: SessionDep,
    *,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    pipeline: PipelineDep,
) -> ObservationOut:
    """Submit an observation for an uploaded photo; verification runs in the background."""
    settings = _settings(request)
    user_id = principal.user_id
    await enforce_user_limit(WRITE_LIMITER, settings.observations.write_limit, user_id)
    existing = await _existing_submission(session, body.media_id, user_id=user_id)
    if existing is not None:
        await session.commit()
        _accepted(request, response, existing)
        return await _present_one(session, existing, viewer=_owner_view(user_id))

    prepared = await service.prepare_submission(
        session,
        user_id=user_id,
        data=service.SubmissionInput(
            media_id=body.media_id,
            latitude=body.latitude,
            longitude=body.longitude,
            altitude_m=body.altitude_m,
            coordinate_uncertainty_m=body.coordinate_uncertainty_m,
            location_source=body.location_source,
            observed_at=body.observed_at,
            category_code=body.category_code,
            suggested_species_id=body.suggested_species_id,
            note=body.note,
            visibility=body.visibility,
            location_visibility=body.location_visibility,
        ),
        geo=settings.geo,
    )
    # End the read transaction: moderation and confirm_upload run outside it.
    await session.commit()
    if body.note is not None:
        # Before the upload is confirmed: a refused note stores nothing.
        note = TextSubject(
            surface=ContentSurface.OBSERVATION_NOTE, author_id=user_id, text=body.note
        )
        await require_allowed_text(pipeline, [note])
    await media_service.confirm_upload(
        session, media_id=body.media_id, owner_id=user_id, purpose=MediaPurpose.OBSERVATION
    )

    observation = service.add_submission(session, prepared, user_id=user_id)
    try:
        await session.commit()
    except IntegrityError as exc:
        if not service.is_media_conflict(exc):
            raise
        # A concurrent submission of the same upload won: answer with its
        # observation, without a new event.
        await session.rollback()
        existing = await _existing_submission(session, body.media_id, user_id=user_id)
        if existing is None:
            raise media_service.MediaNotFoundError from None
        await session.commit()
        logger.info("observation_submitted_concurrently", observation_id=str(existing.id))
        _accepted(request, response, existing)
        return await _present_one(session, existing, viewer=_owner_view(user_id))

    logger.info(
        "observation_submitted",
        observation_id=str(observation.id),
        media_id=str(observation.media_id),
        location_visibility=observation.location_visibility.value,
        is_location_sensitive=observation.is_location_sensitive,
    )
    schedule_relay(background_tasks, settings)
    _accepted(request, response, observation)
    return await _present_one(session, observation, viewer=_owner_view(user_id))


@router.get("/mine", response_model=CursorPage[ObservationOut])
async def list_my_observations(
    principal: CurrentPrincipal,
    session: SessionDep,
    codec: CursorCodecDep,
    page: PageRequestDep,
    observation_status: Annotated[
        ObservationStatus | None, Query(alias="status", description="Only this status")
    ] = None,
) -> CursorPage[ObservationOut]:
    """The caller's observations (not deleted), newest first."""
    observations, next_cursor = await service.list_own_observations(
        session,
        principal.user_id,
        status=observation_status,
        limit=page.limit,
        codec=codec,
        cursor=page.cursor,
    )
    return CursorPage[ObservationOut](
        items=await _present(session, observations, viewer=_owner_view(principal.user_id)),
        next_cursor=next_cursor,
    )


@router.get("/{observation_id}", response_model=ObservationOut, name=GET_OBSERVATION_ROUTE)
async def get_observation(
    observation_id: uuid.UUID, principal: OptionalPrincipal, session: SessionDep
) -> ObservationOut:
    """One observation the caller (or an anonymous visitor) may see; else 404."""
    viewer = await social_service.load_viewer(
        session, principal.user_id if principal is not None else None
    )
    observation = await service.get_visible_observation(session, observation_id, viewer=viewer)
    return await _present_one(session, observation, viewer=viewer)


@router.patch("/{observation_id}", response_model=ObservationOut)
async def change_observation_visibility(
    observation_id: uuid.UUID,
    body: ObservationVisibilityUpdate,
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
) -> ObservationOut:
    """Change the caller's observation's content and/or location visibility.

    The row lock serialises the change with deletion, finalisation and expert
    decisions (a decision based on the old version then fails with
    ``stale_version``). Errors: 404 ``observation_not_found``, 422
    ``empty_update`` (no field), 429 ``rate_limited``."""
    settings = _settings(request)
    await enforce_user_limit(WRITE_LIMITER, settings.observations.write_limit, principal.user_id)
    if not body.model_fields_set:
        raise service.EmptyVisibilityUpdateError
    change = await service.change_visibility(
        session,
        observation_id,
        user_id=principal.user_id,
        visibility=body.visibility,
        location_visibility=body.location_visibility,
        geo=settings.geo,
        now=datetime.now(UTC),
    )
    await session.commit()
    observation = change.observation
    if change.changed:
        schedule_relay(background_tasks, settings)
    if change.media_target_changed:
        try:
            await service.sync_media_visibility(db.sessionmaker, observation_id)
        except Exception as exc:
            # The change is committed; the reconcile task repairs the bucket.
            logger.warning(
                "observation_media_sync_failed",
                observation_id=str(observation_id),
                error_type=type(exc).__name__,
            )
    return await _present_one(session, observation, viewer=_owner_view(principal.user_id))


@router.delete("/{observation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_observation(
    observation_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
    background_tasks: BackgroundTasks,
) -> Response:
    """Soft-delete the caller's observation (idempotent); its photo becomes private."""
    observation = await service.lock_own_observation(
        session, observation_id, user_id=principal.user_id
    )
    deleted = service.soft_delete(session, observation, now=datetime.now(UTC))
    media_id = observation.media_id
    await session.commit()
    if deleted:
        schedule_relay(background_tasks, _settings(request))
    # Also on a repeated DELETE: the move is convergent, so repeating the
    # request finishes a move that failed earlier.
    try:
        await media_service.set_visibility(session, media_id, ContentVisibility.PRIVATE)
    except Exception as exc:
        # The deletion is committed; the reconcile task retries the move.
        logger.warning(
            "observation_media_privatise_failed",
            observation_id=str(observation_id),
            error_type=type(exc).__name__,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Observations of one species ------------------------------------------------


def _card_location(
    card: service.ObservationCard, species: species_service.SpeciesBrief
) -> ObservationLocationOut | None:
    """The card's public location; none for a sensitive species or a hidden location."""
    if species.is_location_sensitive or card.location.visibility is LocationVisibility.HIDDEN:
        return None
    return _public_location_out(card.location)


@species_observations_router.get(
    "/species/{species_id}/observations", response_model=CursorPage[ObservationCardOut]
)
async def list_species_observations(
    species_id: uuid.UUID,
    principal: OptionalPrincipal,
    session: ReadSessionDep,
    *,
    codec: CursorCodecDep,
    limit: Annotated[
        int, Query(ge=1, le=SPECIES_PAGE_MAX, description="Maximum number of items")
    ] = DEFAULT_PAGE_LIMIT,
    cursor: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=MAX_CURSOR_LENGTH,
            description="Opaque cursor from the previous page's next_cursor",
        ),
    ] = None,
) -> CursorPage[ObservationCardOut]:
    """Recent verified observations of one species the caller may read."""
    species = (await species_service.get_species_briefs(session, [species_id])).get(species_id)
    if species is None or not species.is_active:
        raise species_service.SpeciesNotFoundError
    viewer = await social_service.load_viewer(
        session, principal.user_id if principal is not None else None
    )
    cards, next_cursor = await service.list_species_observations(
        session, species_id, viewer=viewer, limit=limit, codec=codec, cursor=cursor
    )
    observers = await social_service.viewable_authors(
        session, viewer, {card.user_id for card in cards}
    )
    media = await media_service.get_media_briefs(session, [card.media_id for card in cards])
    species_body = _species_body(species)
    items = [
        ObservationCardOut(
            id=card.observation_id,
            species=species_body,
            observed_at=card.observed_at,
            verified_at=card.verified_at,
            media=await _media_out(media.get(card.media_id)),
            observer=public_user_out(observers.get(card.user_id), viewer),
            location=_card_location(card, species),
        )
        for card in cards
    ]
    return CursorPage[ObservationCardOut](items=items, next_cursor=next_cursor)
