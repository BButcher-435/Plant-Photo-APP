"""Observations API (``/api/v1/observations``).

* ``POST /observations`` - submit an observation for an uploaded photo
  (permission ``observation:submit``). The photo's upload is confirmed, the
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
  in any status; everyone else only when it is ``verified`` and ``public``.
  Followers-only content is owner-only until Phase 4. Otherwise 404.
* ``DELETE /observations/{id}`` - the observer soft-deletes it (records
  ``observation.deleted``) and its photo derivatives become private; 204,
  also when it was already deleted.

Responses never contain the raw point, the GPS altitude, EXIF or an original
upload key, not even for the observer (see
:func:`app.modules.observations.service.public_location`).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import get_db_session
from app.core.enums import ContentVisibility
from app.core.pagination import CursorCodecDep, CursorPage, PageRequestDep
from app.core.security import Permission
from app.events.publisher import schedule_relay
from app.modules.auth import service as auth_service
from app.modules.auth.dependencies import (
    CurrentPrincipal,
    OptionalPrincipal,
    Principal,
    require_permission,
)
from app.modules.media import service as media_service
from app.modules.media.enums import MediaPurpose
from app.modules.observations import service
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from app.modules.observations.schemas import (
    H3CellOut,
    ObservationCreate,
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationOut,
    ObservationSpeciesOut,
    ObservationUserOut,
)
from app.modules.species import service as species_service

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/observations", tags=["observations"])

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
SubmitterDep = Annotated[Principal, Depends(require_permission(Permission.OBSERVATION_SUBMIT))]

GET_OBSERVATION_ROUTE = "get_observation"


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


# --- Presentation ---------------------------------------------------------------


def _species_out(brief: species_service.SpeciesBrief | None) -> ObservationSpeciesOut | None:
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
    )


def _location_out(observation: Observation) -> ObservationLocationOut:
    location = service.public_location(observation)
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


async def _present(
    session: AsyncSession, observations: Sequence[Observation], *, viewer_id: uuid.UUID | None
) -> list[ObservationOut]:
    """Response bodies of ``observations`` (which ``viewer_id`` may see)."""
    profiles = await auth_service.get_public_profiles(
        session, {observation.user_id for observation in observations}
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
        profile = profiles.get(observation.user_id)
        is_owner = viewer_id is not None and observation.user_id == viewer_id
        bodies.append(
            ObservationOut(
                id=observation.id,
                user=(
                    ObservationUserOut(
                        id=profile.user_id,
                        username=profile.username,
                        display_name=profile.display_name,
                    )
                    if profile is not None
                    else None
                ),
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
    session: AsyncSession, observation: Observation, *, viewer_id: uuid.UUID | None
) -> ObservationOut:
    (body,) = await _present(session, [observation], viewer_id=viewer_id)
    return body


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
) -> ObservationOut:
    """Submit an observation for an uploaded photo; verification runs in the background."""
    settings = _settings(request)
    user_id = principal.user_id
    existing = await _existing_submission(session, body.media_id, user_id=user_id)
    if existing is not None:
        await session.commit()
        _accepted(request, response, existing)
        return await _present_one(session, existing, viewer_id=user_id)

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
    # End the read transaction: confirm_upload owns its transactions.
    await session.commit()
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
        return await _present_one(session, existing, viewer_id=user_id)

    logger.info(
        "observation_submitted",
        observation_id=str(observation.id),
        media_id=str(observation.media_id),
        location_visibility=observation.location_visibility.value,
        is_location_sensitive=observation.is_location_sensitive,
    )
    schedule_relay(background_tasks, settings)
    _accepted(request, response, observation)
    return await _present_one(session, observation, viewer_id=user_id)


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
        items=await _present(session, observations, viewer_id=principal.user_id),
        next_cursor=next_cursor,
    )


@router.get("/{observation_id}", response_model=ObservationOut, name=GET_OBSERVATION_ROUTE)
async def get_observation(
    observation_id: uuid.UUID, principal: OptionalPrincipal, session: SessionDep
) -> ObservationOut:
    """One observation the caller (or an anonymous visitor) may see; else 404."""
    viewer_id = principal.user_id if principal is not None else None
    observation = await service.get_visible_observation(
        session, observation_id, viewer_id=viewer_id
    )
    return await _present_one(session, observation, viewer_id=viewer_id)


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
