"""Observations use cases: submission, visibility, listing and soft deletion.

Services receive an :class:`~sqlalchemy.ext.asyncio.AsyncSession` and never
commit; the router owns every transaction boundary. Other modules are used
only through their public interfaces (``media.service``, ``species.service``,
``settings.service``); side effects elsewhere travel as outbox events
(``observation.submitted``, ``observation.deleted``).

Submission (``POST /observations``, composed by the router)
-----------------------------------------------------------
1. :func:`find_by_media` answers a repeated submission of the same upload
   with the existing observation (idempotent per ``media_id``).
2. :func:`prepare_submission` validates the input (``observed_at`` window,
   category, suggested species) and computes the stored location with
   :func:`app.modules.observations.geo.generalize_location`. The location
   is sensitive (generalised at H3 resolution 6 or coarser) unless a
   suggested species says otherwise: until the species is known, it is
   treated as sensitive (fail closed).
3. The router confirms the upload (``media.service.confirm_upload``, which
   owns its transactions), then adds :func:`new_observation` and the
   ``observation.submitted`` event in one transaction. A concurrent
   submission of the same upload loses on ``uq_observations_media_id``
   (:func:`is_media_conflict`) and answers with the winner's observation.

Visibility
----------
The observer sees their observation in every status until they delete it.
Everyone else (anonymous callers included) sees it only when it is
``verified``, not deleted and ``public``. Followers-only and private
observations stay owner-only until the social module (Phase 4) can tell who
follows whom. Anything not visible is 404 ``observation_not_found``, so the
existence of a private observation is never revealed.

Location privacy
----------------
:func:`public_location` is the single serialisation rule: ``hidden`` gives
no coordinates and no cell (``generalized_grid_id`` is stored for
aggregation only), ``generalized`` the cell centre and the cell, ``exact``
the point, the public altitude and the cell. Only the public columns are
read; the raw point and altitude are deferred-with-raiseload columns that
nothing here loads.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Final

import sqlalchemy as sa
import structlog
from geoalchemy2.shape import to_shape
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import GeoSettings
from app.core.db import violated_constraint
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.orm import uuid7
from app.core.pagination import CursorCodec, keyset_condition, paginate
from app.events.events import ObservationDeleted, ObservationSubmitted
from app.events.outbox import record_event
from app.modules.observations.enums import LocationSource, ObservationStatus
from app.modules.observations.geo import (
    GeneralizedLocation,
    cell_to_str,
    generalize_location,
    point_wkb,
)
from app.modules.observations.models import Observation
from app.modules.settings import service as settings_service
from app.modules.species import service as species_service

logger = structlog.get_logger(__name__)

# ``observed_at`` must lie in [OBSERVED_AT_MIN, now + OBSERVED_AT_MAX_AHEAD]:
# a small allowance for device clocks running ahead, nothing from the future.
OBSERVED_AT_MAX_AHEAD: Final = timedelta(minutes=5)
OBSERVED_AT_MIN: Final = datetime(1900, 1, 1, tzinfo=UTC)
# Cursor scope of ``GET /observations/mine`` (sort key: created_at, id).
MINE_CURSOR_SCOPE: Final = "observations.mine"
MEDIA_UNIQUE_CONSTRAINT: Final = "uq_observations_media_id"


# --- Errors ---------------------------------------------------------------------


class ObservationNotFoundError(NotFoundError):
    """Unknown observation, or one the caller may not see (never 403: existence stays hidden)."""

    default_code = "observation_not_found"
    default_detail = "The observation was not found."


class UnknownCategoryError(ValidationError):
    default_code = "unknown_category"
    default_detail = "The category does not exist."


class UnknownSpeciesError(ValidationError):
    default_code = "unknown_species"
    default_detail = "The suggested species does not exist."


class SpeciesCategoryMismatchError(ValidationError):
    default_code = "species_category_mismatch"
    default_detail = "The suggested species does not belong to the chosen category."


class InvalidObservedAtError(ValidationError):
    default_code = "invalid_observed_at"
    default_detail = (
        "observed_at must not be more than 5 minutes in the future or before the year 1900."
    )


class MediaAlreadyUsedError(ConflictError):
    """The upload belongs to an observation the caller has deleted."""

    default_code = "media_already_used"
    default_detail = "This photo belongs to a deleted observation and cannot be submitted again."


# --- Values ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class SubmissionInput:
    """The validated body of a submission (raw position excluded from ``repr``)."""

    media_id: uuid.UUID
    latitude: float = field(repr=False)
    longitude: float = field(repr=False)
    altitude_m: float | None = field(repr=False)
    coordinate_uncertainty_m: float | None
    location_source: LocationSource
    observed_at: datetime
    category_code: str | None
    suggested_species_id: uuid.UUID | None
    note: str | None
    visibility: ContentVisibility
    location_visibility: LocationVisibility | None


@dataclass(frozen=True, slots=True, kw_only=True)
class PreparedSubmission:
    """Everything needed to insert the observation, computed before any side effect."""

    data: SubmissionInput
    observed_at: datetime
    suggested_species: species_service.SpeciesBrief | None
    # The client's category, else the suggested species' category: a categorised
    # observation reaches only the experts of that category (review scope).
    category_code: str | None
    is_location_sensitive: bool
    requested_location_visibility: LocationVisibility
    location: GeneralizedLocation = field(repr=False)


@dataclass(frozen=True, slots=True)
class PublicLocation:
    """The public representation of an observation's location (see the module docstring)."""

    visibility: LocationVisibility
    latitude: float | None
    longitude: float | None
    public_altitude_m: float | None
    cell: str | None
    cell_resolution: int | None


# --- Submission -----------------------------------------------------------------


def check_observed_at(observed_at: datetime, *, now: datetime) -> datetime:
    """``observed_at`` in UTC; :class:`InvalidObservedAtError` outside the allowed window."""
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise InvalidObservedAtError
    moment = observed_at.astimezone(UTC)
    if moment < OBSERVED_AT_MIN or moment > now + OBSERVED_AT_MAX_AHEAD:
        raise InvalidObservedAtError
    return moment


async def check_references(
    session: AsyncSession, *, category_code: str | None, suggested_species_id: uuid.UUID | None
) -> species_service.SpeciesBrief | None:
    """Validate the category and the suggested species; return the species' brief.

    The category must be active; the species must exist, be active and, when
    both are given, belong to the category.
    """
    if category_code is not None and not await species_service.category_exists(
        session, category_code
    ):
        raise UnknownCategoryError
    if suggested_species_id is None:
        return None
    species = await species_service.get_species_brief(session, suggested_species_id)
    if species is None or not species.is_active:
        raise UnknownSpeciesError
    if category_code is not None and species.category_code != category_code:
        raise SpeciesCategoryMismatchError
    return species


async def prepare_submission(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    data: SubmissionInput,
    geo: GeoSettings,
    now: datetime | None = None,
) -> PreparedSubmission:
    """Validate a submission and compute its stored location (reads only, no side effect).

    Raises :class:`InvalidObservedAtError`, :class:`UnknownCategoryError`,
    :class:`UnknownSpeciesError`, :class:`SpeciesCategoryMismatchError` or
    ``InvalidCoordinatesError`` (422 ``invalid_coordinates``).
    """
    observed_at = check_observed_at(data.observed_at, now=now or datetime.now(UTC))
    species = await check_references(
        session,
        category_code=data.category_code,
        suggested_species_id=data.suggested_species_id,
    )
    # Fail closed: without a species the location is treated as sensitive.
    is_sensitive = species.is_location_sensitive if species is not None else True
    requested = data.location_visibility or await settings_service.get_location_precision(
        session, user_id
    )
    location = generalize_location(
        latitude=data.latitude,
        longitude=data.longitude,
        altitude_m=data.altitude_m,
        requested=requested,
        is_sensitive=is_sensitive,
        geo=geo,
    )
    return PreparedSubmission(
        data=data,
        observed_at=observed_at,
        suggested_species=species,
        category_code=data.category_code or (species.category_code if species else None),
        is_location_sensitive=is_sensitive,
        requested_location_visibility=requested,
        location=location,
    )


def new_observation(prepared: PreparedSubmission, *, user_id: uuid.UUID) -> Observation:
    """The ``pending`` observation of a prepared submission (not added to a session)."""
    data = prepared.data
    location = prepared.location
    public_point = (
        point_wkb(location.public_latitude, location.public_longitude)
        if location.public_latitude is not None and location.public_longitude is not None
        else None
    )
    return Observation(
        # Set here (not at flush) so that the event can reference it.
        id=uuid7(),
        user_id=user_id,
        media_id=data.media_id,
        category_code=prepared.category_code,
        user_suggested_species_id=data.suggested_species_id,
        status=ObservationStatus.PENDING,
        raw_location=point_wkb(data.latitude, data.longitude),
        altitude_m=data.altitude_m,
        coordinate_uncertainty_m=data.coordinate_uncertainty_m,
        location_source=data.location_source,
        is_location_sensitive=prepared.is_location_sensitive,
        requested_location_visibility=prepared.requested_location_visibility,
        location_visibility=location.location_visibility,
        generalized_grid_id=location.grid_id,
        grid_resolution=location.grid_resolution,
        public_location=public_point,
        public_altitude_m=location.public_altitude_m,
        observed_at=prepared.observed_at,
        note=data.note,
        visibility=data.visibility,
    )


def add_submission(
    session: AsyncSession, prepared: PreparedSubmission, *, user_id: uuid.UUID
) -> Observation:
    """Add the observation and its ``observation.submitted`` event to the unit of work."""
    observation = new_observation(prepared, user_id=user_id)
    session.add(observation)
    record_event(
        session,
        ObservationSubmitted(
            observation_id=observation.id, user_id=user_id, media_id=observation.media_id
        ),
    )
    return observation


async def find_by_media(session: AsyncSession, media_id: uuid.UUID) -> Observation | None:
    """The observation of an upload (deleted or not), as currently committed."""
    observation: Observation | None = await session.scalar(
        sa.select(Observation)
        .where(Observation.media_id == media_id)
        .execution_options(populate_existing=True)
    )
    return observation


def is_media_conflict(error: IntegrityError) -> bool:
    """Whether ``error`` is the unique violation of a second observation for one upload."""
    return violated_constraint(error) == MEDIA_UNIQUE_CONSTRAINT


# --- Reading --------------------------------------------------------------------


def _visible_to(viewer_id: uuid.UUID | None) -> sa.ColumnElement[bool]:
    public = sa.and_(
        Observation.status == ObservationStatus.VERIFIED,
        Observation.visibility == ContentVisibility.PUBLIC,
    )
    if viewer_id is None:
        return public
    return sa.or_(Observation.user_id == viewer_id, public)


async def get_visible_observation(
    session: AsyncSession, observation_id: uuid.UUID, *, viewer_id: uuid.UUID | None
) -> Observation:
    """The observation if ``viewer_id`` (``None``: anonymous) may see it, else 404.

    Deleted observations are invisible to everyone, their observer included.
    """
    observation: Observation | None = await session.scalar(
        sa.select(Observation).where(
            Observation.id == observation_id,
            Observation.deleted_at.is_(None),
            _visible_to(viewer_id),
        )
    )
    if observation is None:
        raise ObservationNotFoundError
    return observation


async def list_own_observations(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    status: ObservationStatus | None,
    limit: int,
    codec: CursorCodec,
    cursor: str | None = None,
) -> tuple[list[Observation], str | None]:
    """The user's non-deleted observations, newest first (``created_at desc, id desc``).

    Keyset pagination with the cursor scope :data:`MINE_CURSOR_SCOPE`; a
    tampered or foreign cursor is 422 ``invalid_cursor``.
    """
    after = codec.decode_optional(cursor, scope=MINE_CURSOR_SCOPE, types=(datetime, uuid.UUID))
    query = sa.select(Observation).where(
        Observation.user_id == user_id, Observation.deleted_at.is_(None)
    )
    if status is not None:
        query = query.where(Observation.status == status)
    if after is not None:
        query = query.where(
            keyset_condition(
                (Observation.created_at.expression, Observation.id.expression),
                after,
                descending=True,
            )
        )
    query = query.order_by(Observation.created_at.desc(), Observation.id.desc()).limit(limit + 1)
    rows = (await session.scalars(query)).all()
    return paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=MINE_CURSOR_SCOPE,
        key=lambda observation: (observation.created_at, observation.id),
    )


def public_location(observation: Observation) -> PublicLocation:
    """The public representation of ``observation``'s location (module docstring rule)."""
    visibility = LocationVisibility(observation.location_visibility)
    if visibility is LocationVisibility.HIDDEN or observation.public_location is None:
        return PublicLocation(LocationVisibility.HIDDEN, None, None, None, None, None)
    point = to_shape(observation.public_location)
    altitude = observation.public_altitude_m if visibility is LocationVisibility.EXACT else None
    return PublicLocation(
        visibility=visibility,
        latitude=float(point.y),
        longitude=float(point.x),
        public_altitude_m=altitude,
        cell=cell_to_str(observation.generalized_grid_id),
        cell_resolution=observation.grid_resolution,
    )


# --- Deletion -------------------------------------------------------------------


async def lock_own_observation(
    session: AsyncSession, observation_id: uuid.UUID, *, user_id: uuid.UUID
) -> Observation:
    """The caller's observation, locked ``FOR UPDATE`` and freshly loaded; else 404.

    The lock serialises a deletion with the verification pipeline's finalise
    step and with expert decisions (both lock the row too).
    """
    observation: Observation | None = await session.scalar(
        sa.select(Observation)
        .where(Observation.id == observation_id, Observation.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if observation is None:
        raise ObservationNotFoundError
    return observation


def soft_delete(session: AsyncSession, observation: Observation, *, now: datetime) -> bool:
    """Mark a locked observation deleted and record ``observation.deleted``.

    Goes through the ORM, so ``version_id`` is bumped and a pending expert
    decision based on the old version fails with ``stale_version``. Returns
    ``False`` (and records nothing) when it was already deleted.
    """
    if observation.deleted_at is not None:
        return False
    was_verified = observation.status is ObservationStatus.VERIFIED
    observation.deleted_at = now
    record_event(
        session,
        ObservationDeleted(
            observation_id=observation.id,
            user_id=observation.user_id,
            was_verified=was_verified,
        ),
    )
    logger.info(
        "observation_deleted", observation_id=str(observation.id), was_verified=was_verified
    )
    return True
