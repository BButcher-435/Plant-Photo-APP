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
Everyone else sees it only when it is ``verified``, not deleted, the observer
is not block-related to the viewer (either direction), and its content is
``public``, or ``followers`` with the viewer an accepted follower of an
active observer (:func:`viewable_observation_ids`; the viewer's relations
come from the social module as :class:`~app.core.viewer.ViewerRelations`,
this module never imports ``social``). Anything not visible is 404
``observation_not_found``, so the existence of a private observation is
never revealed.

Location privacy
----------------
:func:`public_location` is the single serialisation rule: ``hidden`` gives
no coordinates and no cell (``generalized_grid_id`` is stored for
aggregation only), ``generalized`` the cell centre and the cell, ``exact``
the point, the public altitude and the cell. Only the public columns are
read; the raw point and altitude are deferred-with-raiseload columns that
nothing here loads.

Projection API (Phase 3)
------------------------
Other modules' consumers and read paths learn about observations only
through :class:`ProjectionFacts`, :class:`ObservationCard` and
:class:`MapPointRow`. They carry the public representation of the location
(:class:`~app.core.geo.PublicPoint`: the exact public point or the cell
centre; nothing for hidden locations, whose stored cell is withheld too)
and never ``raw_location`` or ``altitude_m``. ``category_code`` there is the
category of the VERIFIED species (resolved through the species service),
never ``observations.category_code`` (the upload choice). The contest region
test (:func:`observation_in_region`) also uses the public point.
:func:`lock_projection_facts` takes ``FOR SHARE`` on the row: a deletion
locks it ``FOR UPDATE``, so a projection consumer either sees the deletion or
commits before it (and the deletion's event then removes the projection).
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import sqlalchemy as sa
import structlog
from geoalchemy2 import Geography
from geoalchemy2.shape import to_shape
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import undefer

from app.core import geo as core_geo
from app.core.config import GeoSettings
from app.core.db import violated_constraint
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.geo import SRID_WGS84
from app.core.orm import uuid7, uuid_array_param, uuid_in
from app.core.pagination import CursorCodec, keyset_condition, paginate
from app.core.viewer import ViewerRelations
from app.events.events import (
    ObservationDeleted,
    ObservationSubmitted,
    ObservationVisibilityChanged,
)
from app.events.outbox import record_event
from app.modules.auth import service as auth_service
from app.modules.observations.enums import (
    LocationSource,
    ObservationStatus,
    VerificationMethod,
)
from app.modules.observations.geo import (
    GeneralizedLocation,
    cell_to_str,
    generalize_location,
    point_wkb,
    regeneralize,
    validate_coordinates,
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
# Cursor scope of ``GET /species/{species_id}/observations`` (key: verified_at, id; descending).
SPECIES_CURSOR_SCOPE: Final = "observations.species"
# Scan rounds of one species page: a round tops up rows dropped for inactive observers.
SPECIES_SCAN_ROUNDS: Final = 3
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


class EmptyVisibilityUpdateError(ValidationError):
    default_code = "empty_update"
    default_detail = "Send visibility and/or location_visibility."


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


def _may_view(
    *,
    viewer: ViewerRelations,
    owner_id: uuid.UUID,
    status: ObservationStatus,
    visibility: ContentVisibility,
    deleted: bool,
    owner_active: Callable[[uuid.UUID], bool],
) -> bool:
    """The observation read rule (module docstring) over one observation's facts."""
    if deleted:
        return False
    if viewer.is_self(owner_id):
        return True
    if viewer.blocks(owner_id) or status is not ObservationStatus.VERIFIED:
        return False
    if visibility is ContentVisibility.PUBLIC:
        return True
    return (
        visibility is ContentVisibility.FOLLOWERS
        and viewer.follows(owner_id)
        and owner_active(owner_id)
    )


async def _active_followed_owners(
    session: AsyncSession,
    viewer: ViewerRelations,
    rows: Iterable[tuple[uuid.UUID, ContentVisibility]],
) -> set[uuid.UUID]:
    """Active owners among the followers-only rows the viewer could see as a follower."""
    candidates = {
        owner_id
        for owner_id, visibility in rows
        if visibility is ContentVisibility.FOLLOWERS
        and viewer.follows(owner_id)
        and not viewer.is_self(owner_id)
    }
    return await auth_service.active_user_ids(session, candidates) if candidates else set()


async def viewable_observation_ids(
    session: AsyncSession, viewer: ViewerRelations, ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """The ids among ``ids`` that ``viewer`` may read (the module docstring rule).

    Live, and: the viewer is the observer; or the observer is not
    block-related to the viewer, the observation is verified, and its content
    is public, or followers-only with the viewer an accepted follower of an
    active observer.
    """
    wanted = list(set(ids))
    if not wanted:
        return set()
    rows = (
        await session.execute(
            sa.select(
                Observation.id, Observation.user_id, Observation.status, Observation.visibility
            ).where(uuid_in(Observation.id, wanted), Observation.deleted_at.is_(None))
        )
    ).all()
    active = await _active_followed_owners(
        session, viewer, ((row.user_id, ContentVisibility(row.visibility)) for row in rows)
    )
    return {
        row.id
        for row in rows
        if _may_view(
            viewer=viewer,
            owner_id=row.user_id,
            status=ObservationStatus(row.status),
            visibility=ContentVisibility(row.visibility),
            deleted=False,
            owner_active=active.__contains__,
        )
    }


async def get_visible_observation(
    session: AsyncSession, observation_id: uuid.UUID, *, viewer: ViewerRelations
) -> Observation:
    """The observation if ``viewer`` may read it (:func:`viewable_observation_ids`), else 404.

    Deleted observations are invisible to everyone, their observer included.
    """
    observation: Observation | None = await session.scalar(
        sa.select(Observation).where(
            Observation.id == observation_id, Observation.deleted_at.is_(None)
        )
    )
    if observation is None:
        raise ObservationNotFoundError
    visibility = ContentVisibility(observation.visibility)
    active = await _active_followed_owners(session, viewer, [(observation.user_id, visibility)])
    if not _may_view(
        viewer=viewer,
        owner_id=observation.user_id,
        status=ObservationStatus(observation.status),
        visibility=visibility,
        deleted=False,
        owner_active=active.__contains__,
    ):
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


_HIDDEN_LOCATION: Final = PublicLocation(LocationVisibility.HIDDEN, None, None, None, None, None)


def _public_location_of(
    visibility: LocationVisibility,
    *,
    latitude: float | None,
    longitude: float | None,
    public_altitude_m: float | None,
    grid_id: int,
    grid_resolution: int,
) -> PublicLocation:
    """The module docstring rule over the public columns of a row."""
    visibility = LocationVisibility(visibility)
    if visibility is LocationVisibility.HIDDEN or latitude is None or longitude is None:
        return _HIDDEN_LOCATION
    altitude = public_altitude_m if visibility is LocationVisibility.EXACT else None
    return PublicLocation(
        visibility=visibility,
        latitude=float(latitude),
        longitude=float(longitude),
        public_altitude_m=altitude,
        cell=cell_to_str(grid_id),
        cell_resolution=grid_resolution,
    )


def public_location(observation: Observation) -> PublicLocation:
    """The public representation of ``observation``'s location (module docstring rule)."""
    point = (
        to_shape(observation.public_location) if observation.public_location is not None else None
    )
    return _public_location_of(
        observation.location_visibility,
        latitude=float(point.y) if point is not None else None,
        longitude=float(point.x) if point is not None else None,
        public_altitude_m=observation.public_altitude_m,
        grid_id=observation.generalized_grid_id,
        grid_resolution=observation.grid_resolution,
    )


# --- Deletion -------------------------------------------------------------------


def _with_raw_location(query: sa.Select[Any]) -> sa.Select[Any]:
    """``query`` loading the raw point and altitude too (re-generalisation only)."""
    return query.options(undefer(Observation.raw_location), undefer(Observation.altitude_m))


async def lock_own_observation(
    session: AsyncSession,
    observation_id: uuid.UUID,
    *,
    user_id: uuid.UUID,
    with_location: bool = False,
) -> Observation:
    """The caller's observation, locked ``FOR UPDATE`` and freshly loaded; else 404.

    The lock serialises a deletion with the verification pipeline's finalise
    step and with expert decisions (both lock the row too).
    ``with_location`` also loads the raw point and altitude, for a
    re-generalisation (:func:`change_visibility`); nothing else needs them.
    """
    query = (
        sa.select(Observation)
        .where(Observation.id == observation_id, Observation.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if with_location:
        query = _with_raw_location(query)
    observation: Observation | None = await session.scalar(query)
    if observation is None:
        raise ObservationNotFoundError
    return observation


async def remove_by_moderator(
    session: AsyncSession, observation_id: uuid.UUID, *, now: datetime
) -> uuid.UUID | None:
    """Delete an observation for a moderator (report resolution).

    Locks the row ``FOR UPDATE`` and soft-deletes it (recording
    ``observation.deleted``). Returns the owner's id, or ``None`` when the
    observation is unknown or already deleted. After the commit the caller
    runs :func:`sync_media_visibility`.
    """
    observation: Observation | None = await session.scalar(
        sa.select(Observation)
        .where(Observation.id == observation_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if observation is None or not soft_delete(session, observation, now=now):
        return None
    # Written now: a later read in this transaction (sessions do not autoflush,
    # and the lock above re-reads with populate_existing) sees the deletion.
    await session.flush()
    logger.info("observation_removed_by_moderator", observation_id=str(observation_id))
    return observation.user_id


def desired_media_visibility(
    *, status: ObservationStatus, visibility: ContentVisibility, deleted: bool
) -> ContentVisibility:
    """PUBLIC only for verified, public, non-deleted observations; PRIVATE otherwise."""
    if status is ObservationStatus.VERIFIED and visibility is ContentVisibility.PUBLIC:
        return ContentVisibility.PRIVATE if deleted else ContentVisibility.PUBLIC
    return ContentVisibility.PRIVATE


async def sync_media_visibility(
    session_factory: async_sessionmaker[AsyncSession], observation_id: uuid.UUID
) -> bool:
    """Put the observation's photo derivatives where its committed state says.

    Delegates to
    :func:`app.modules.observations.verification.pipeline.sync_media_visibility`
    (imported here at call time: the pipeline module imports this one).
    Call it after the change was committed; returns whether derivatives moved.
    """
    from app.modules.observations.verification import pipeline  # noqa: PLC0415

    return await pipeline.sync_media_visibility(session_factory, observation_id)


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


# --- Projection API (Phase 3) ---------------------------------------------------

# The public position types live in app.core.geo (shared with app.core.public_read);
# re-exported here for the callers of the projection API.
PublicPoint = core_geo.PublicPoint
BBox = core_geo.BBox

DEFAULT_BETWEEN_LIMIT: Final = 1000
# ``recent_public_near`` prefilter: kilometres per degree of longitude at the equator
# and the clamp of the expanded box (see the function).
_KM_PER_DEGREE: Final = 111.32
_MIN_EXPAND_DEGREES: Final = 0.0001
_MAX_EXPAND_DEGREES: Final = 10.0


@dataclass(frozen=True, slots=True)
class ProjectionFacts:
    """What a projection consumer needs to know about one observation.

    ``visibility`` is the content visibility, ``location_visibility`` the
    effective location visibility. ``public_point`` is the exact public
    point or the generalised cell centre; ``cell``/``cell_resolution`` the
    stored generalised H3 cell (int64). All three are ``None`` for a hidden
    location (fail closed: a hidden location feeds no aggregate).
    ``category_code`` is the verified species' category (``None`` without a
    species).
    """

    observation_id: uuid.UUID
    user_id: uuid.UUID
    status: ObservationStatus
    is_deleted: bool
    visibility: ContentVisibility
    location_visibility: LocationVisibility
    species_id: uuid.UUID | None
    category_code: str | None
    is_location_sensitive: bool
    observed_at: datetime
    verified_at: datetime | None
    verification_method: VerificationMethod | None
    confidence_score: float | None
    media_id: uuid.UUID
    public_point: core_geo.PublicPoint | None
    cell: int | None
    cell_resolution: int | None


@dataclass(frozen=True, slots=True)
class MapPointRow:
    """A verified, public, non-sensitive observation shown as a map point
    (public representation of the location; ``category_code`` of the species).

    ``location_visibility`` is the effective visibility (``exact`` or
    ``generalized``; hidden locations are never map points) and ``cell`` the H3
    cell (hex) whose centre a generalized point is (``None`` for an exact
    point): the cell adds nothing to what the point already shows.
    """

    observation_id: uuid.UUID
    species_id: uuid.UUID
    category_code: str
    latitude: float
    longitude: float
    observed_at: datetime
    media_id: uuid.UUID
    location_visibility: LocationVisibility = LocationVisibility.EXACT
    cell: str | None = None


@dataclass(frozen=True, slots=True)
class ObservationCard:
    """An observation as feeds and lists render it (any status: callers filter)."""

    observation_id: uuid.UUID
    user_id: uuid.UUID
    species_id: uuid.UUID | None
    category_code: str | None
    observed_at: datetime
    verified_at: datetime | None
    visibility: ContentVisibility
    location: PublicLocation
    media_id: uuid.UUID
    is_deleted: bool
    status: ObservationStatus


def _public_latitude() -> sa.ColumnElement[float]:
    return sa.func.ST_Y(Observation.public_location).label("public_latitude")


def _public_longitude() -> sa.ColumnElement[float]:
    return sa.func.ST_X(Observation.public_location).label("public_longitude")


def _fact_columns() -> tuple[Any, ...]:
    """Public columns only: never ``raw_location`` or ``altitude_m``."""
    return (
        Observation.id,
        Observation.user_id,
        Observation.status,
        Observation.deleted_at,
        Observation.visibility,
        Observation.location_visibility,
        Observation.species_id,
        Observation.is_location_sensitive,
        Observation.observed_at,
        Observation.verified_at,
        Observation.verification_method,
        Observation.confidence_score,
        Observation.media_id,
        Observation.generalized_grid_id,
        Observation.grid_resolution,
        _public_latitude(),
        _public_longitude(),
    )


async def _categories_of(session: AsyncSession, rows: Iterable[Any]) -> dict[uuid.UUID, str]:
    species_ids = {row.species_id for row in rows if row.species_id is not None}
    return await species_service.category_codes(session, species_ids)


def _projection_facts(row: Any, categories: dict[uuid.UUID, str]) -> ProjectionFacts:
    location_visibility = LocationVisibility(row.location_visibility)
    hidden = location_visibility is LocationVisibility.HIDDEN or row.public_latitude is None
    return ProjectionFacts(
        observation_id=row.id,
        user_id=row.user_id,
        status=ObservationStatus(row.status),
        is_deleted=row.deleted_at is not None,
        visibility=ContentVisibility(row.visibility),
        location_visibility=location_visibility,
        species_id=row.species_id,
        category_code=categories.get(row.species_id) if row.species_id is not None else None,
        is_location_sensitive=row.is_location_sensitive,
        observed_at=row.observed_at,
        verified_at=row.verified_at,
        verification_method=(
            VerificationMethod(row.verification_method)
            if row.verification_method is not None
            else None
        ),
        confidence_score=row.confidence_score,
        media_id=row.media_id,
        public_point=(
            None
            if hidden
            else core_geo.PublicPoint(float(row.public_latitude), float(row.public_longitude))
        ),
        cell=None if hidden else row.generalized_grid_id,
        cell_resolution=None if hidden else row.grid_resolution,
    )


async def lock_projection_facts(
    session: AsyncSession, observation_id: uuid.UUID
) -> ProjectionFacts | None:
    """The observation's :class:`ProjectionFacts`, its row locked ``FOR SHARE``
    until the caller's transaction ends; ``None`` if it does not exist.

    Deletion locks the row ``FOR UPDATE``: the two serialise (module docstring).
    """
    row = (
        await session.execute(
            sa.select(*_fact_columns())
            .where(Observation.id == observation_id)
            .with_for_update(read=True)
        )
    ).first()
    if row is None:
        return None
    return _projection_facts(row, await _categories_of(session, [row]))


async def get_projection_facts(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, ProjectionFacts]:
    """:class:`ProjectionFacts` of the existing observations among ``ids`` (no lock)."""
    wanted = set(ids)
    if not wanted:
        return {}
    rows = (
        await session.execute(sa.select(*_fact_columns()).where(uuid_in(Observation.id, wanted)))
    ).all()
    categories = await _categories_of(session, rows)
    return {row.id: _projection_facts(row, categories) for row in rows}


def _verified_live() -> list[sa.ColumnElement[bool]]:
    return [Observation.status == ObservationStatus.VERIFIED, Observation.deleted_at.is_(None)]


async def verified_species_of_user(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    visibility: ContentVisibility | None = None,
) -> list[tuple[uuid.UUID, int]]:
    """``(species_id, count)`` of the user's verified, non-deleted observations,
    by species id (``ix_observations_user_verified``); with ``visibility``, only
    the observations of that content visibility."""
    conditions = [Observation.user_id == user_id, *_verified_live()]
    if visibility is not None:
        conditions.append(Observation.visibility == visibility)
    rows = await session.execute(
        sa.select(Observation.species_id, sa.func.count())
        .where(*conditions)
        .group_by(Observation.species_id)
        .order_by(Observation.species_id)
    )
    return [(species_id, int(count)) for species_id, count in rows if species_id is not None]


async def verified_observations_between(
    session: AsyncSession,
    user_id: uuid.UUID,
    start: datetime,
    end: datetime,
    *,
    limit: int = DEFAULT_BETWEEN_LIMIT,
) -> list[ProjectionFacts]:
    """The user's verified, non-deleted observations with ``observed_at`` in
    ``[start, end)``, oldest first (``observed_at``, id), at most ``limit``."""
    if limit < 1:
        return []
    rows = (
        await session.execute(
            sa.select(*_fact_columns())
            .where(
                Observation.user_id == user_id,
                *_verified_live(),
                Observation.observed_at >= start,
                Observation.observed_at < end,
            )
            .order_by(Observation.observed_at, Observation.id)
            .limit(limit)
        )
    ).all()
    categories = await _categories_of(session, rows)
    return [_projection_facts(row, categories) for row in rows]


async def observation_in_region(
    session: AsyncSession, observation_id: uuid.UUID, region_wkb: bytes
) -> bool:
    """Whether the region (WKB or EWKB polygon/multipolygon, read as SRID 4326)
    covers the observation's PUBLIC location.

    False for a hidden location or an unknown observation. ``raw_location``
    is never read: a contest region can only learn what the public map
    already shows.
    """
    region = sa.func.ST_SetSRID(
        sa.func.ST_GeomFromEWKB(sa.bindparam(None, bytes(region_wkb), type_=sa.LargeBinary())),
        SRID_WGS84,
    )
    covered = await session.scalar(
        sa.select(sa.func.ST_Covers(region, Observation.public_location)).where(
            Observation.id == observation_id,
            Observation.location_visibility != LocationVisibility.HIDDEN,
            Observation.public_location.is_not(None),
        )
    )
    return bool(covered)


def _public_map_filter() -> list[sa.ColumnElement[bool]]:
    """Verified, not deleted, content public, species NOT location-sensitive, location shown."""
    return [
        *_verified_live(),
        Observation.visibility == ContentVisibility.PUBLIC,
        Observation.is_location_sensitive.is_(False),
        Observation.location_visibility != LocationVisibility.HIDDEN,
        Observation.public_location.is_not(None),
        Observation.species_id.is_not(None),
    ]


def _map_point_columns() -> tuple[Any, ...]:
    return (
        Observation.id,
        Observation.species_id,
        Observation.observed_at,
        Observation.media_id,
        Observation.location_visibility,
        Observation.generalized_grid_id,
        _public_latitude(),
        _public_longitude(),
    )


def _map_point_cell(location_visibility: LocationVisibility, grid_id: int) -> str | None:
    """The cell a generalized point is the centre of; ``None`` for an exact point."""
    if location_visibility is LocationVisibility.GENERALIZED:
        return cell_to_str(grid_id)
    return None


async def _map_points(
    session: AsyncSession, query: sa.Select[Any], category_code: str | None
) -> list[MapPointRow]:
    rows = (await session.execute(query)).all()
    categories = (
        {row.species_id: category_code for row in rows}
        if category_code is not None
        else await _categories_of(session, rows)
    )
    points: list[MapPointRow] = []
    for row in rows:
        if row.species_id not in categories:
            continue
        location_visibility = LocationVisibility(row.location_visibility)
        points.append(
            MapPointRow(
                observation_id=row.id,
                species_id=row.species_id,
                category_code=categories[row.species_id],
                latitude=float(row.public_latitude),
                longitude=float(row.public_longitude),
                observed_at=row.observed_at,
                media_id=row.media_id,
                location_visibility=location_visibility,
                cell=_map_point_cell(location_visibility, row.generalized_grid_id),
            )
        )
    return points


def _any_species(ids: list[uuid.UUID]) -> sa.ColumnElement[bool]:
    array = sa.bindparam(None, ids, type_=ARRAY(PG_UUID(as_uuid=True)))
    return Observation.species_id == sa.any_(array)


async def public_points_in_bbox(
    session: AsyncSession,
    *,
    bbox: core_geo.BBox,
    category_code: str | None,
    species_id: uuid.UUID | None,
    limit: int,
) -> list[MapPointRow]:
    """Map points inside ``bbox``: verified, not deleted, content public, NOT
    location-sensitive, location not hidden; newest verification first, at
    most ``limit``.

    The viewport test is ``public_location && envelope`` (the GiST index on
    ``public_location``). ``category_code`` filters by the verified species'
    category (``species_id = ANY(...)`` over the category's species).
    """
    if limit < 1:
        return []
    query = sa.select(*_map_point_columns()).where(
        *_public_map_filter(),
        Observation.public_location.op("&&")(
            sa.func.ST_MakeEnvelope(
                bbox.min_lon, bbox.min_lat, bbox.max_lon, bbox.max_lat, SRID_WGS84
            )
        ),
    )
    if species_id is not None:
        query = query.where(Observation.species_id == species_id)
    if category_code is not None:
        category_species = await species_service.species_ids_in_category(session, category_code)
        if not category_species:
            return []
        query = query.where(_any_species(category_species))
    query = query.order_by(Observation.verified_at.desc(), Observation.id.desc()).limit(limit)
    return await _map_points(session, query, category_code)


def expand_degrees(latitude: float, radius_km: float) -> float:
    """Half-width in degrees of a box around a point at ``latitude`` that
    contains every point within ``radius_km`` (the longitude scale, which is
    never smaller than the latitude one), clamped to
    [:data:`_MIN_EXPAND_DEGREES`, :data:`_MAX_EXPAND_DEGREES`]."""
    cosine = math.cos(math.radians(latitude))
    degrees = _MAX_EXPAND_DEGREES if cosine <= 0 else radius_km / (_KM_PER_DEGREE * cosine)
    return min(_MAX_EXPAND_DEGREES, max(_MIN_EXPAND_DEGREES, degrees))


def recent_public_near_query(
    *, latitude: float, longitude: float, radius_km: float, since: datetime, limit: int
) -> sa.Select[Any]:
    """The query of :func:`recent_public_near` (exposed for plan tests).

    ``public_location && ST_Expand(point, degrees)`` lets the planner use the
    geometry GiST index; the exact geodesic ``ST_DWithin`` on ``geography``
    then keeps the points within ``radius_km``.
    """
    validate_coordinates(latitude, longitude)
    if not (math.isfinite(radius_km) and radius_km > 0):
        msg = "radius_km must be a finite positive number"
        raise ValueError(msg)
    point = sa.func.ST_SetSRID(
        sa.func.ST_MakePoint(
            sa.bindparam(None, float(longitude), type_=sa.Double()),
            sa.bindparam(None, float(latitude), type_=sa.Double()),
        ),
        SRID_WGS84,
    )
    degrees: sa.BindParameter[float] = sa.bindparam(
        None, expand_degrees(latitude, radius_km), type_=sa.Double()
    )
    radius_m: sa.BindParameter[float] = sa.bindparam(
        None, float(radius_km) * 1000.0, type_=sa.Double()
    )
    return (
        sa.select(*_map_point_columns())
        .where(
            *_public_map_filter(),
            Observation.public_location.op("&&")(sa.func.ST_Expand(point, degrees)),
            sa.func.ST_DWithin(
                sa.cast(Observation.public_location, Geography(srid=SRID_WGS84)),
                sa.cast(point, Geography(srid=SRID_WGS84)),
                radius_m,
            ),
            Observation.verified_at >= since,
        )
        .order_by(Observation.verified_at.desc(), Observation.id.desc())
        .limit(limit)
    )


async def recent_public_near(
    session: AsyncSession,
    *,
    latitude: float,
    longitude: float,
    radius_km: float,
    since: datetime,
    limit: int,
) -> list[MapPointRow]:
    """Recently verified map points (same filter as :func:`public_points_in_bbox`)
    within ``radius_km`` of a public point (the centre of a client's ``near``
    cell), verified at or after ``since``, newest first, at most ``limit``.

    Raises :class:`~app.modules.observations.geo.InvalidCoordinatesError`
    for an invalid point and :class:`ValueError` for a non-positive radius.
    """
    if limit < 1:
        return []
    query = recent_public_near_query(
        latitude=latitude, longitude=longitude, radius_km=radius_km, since=since, limit=limit
    )
    return await _map_points(session, query, None)


# The columns of an :class:`ObservationCard` (public columns only).
_OBSERVATION_CARD_COLUMNS: Final = sa.select(
    Observation.id,
    Observation.user_id,
    Observation.species_id,
    Observation.observed_at,
    Observation.verified_at,
    Observation.visibility,
    Observation.location_visibility,
    Observation.public_altitude_m,
    Observation.generalized_grid_id,
    Observation.grid_resolution,
    Observation.media_id,
    Observation.deleted_at,
    Observation.status,
    _public_latitude(),
    _public_longitude(),
)
# Built once: every feed page and recent-nearby read runs it.
_OBSERVATION_CARDS: Final = _OBSERVATION_CARD_COLUMNS.where(
    Observation.id == sa.any_(uuid_array_param("observation_ids"))
)


def _observation_card(row: Any, categories: Mapping[uuid.UUID, str]) -> ObservationCard:
    return ObservationCard(
        observation_id=row.id,
        user_id=row.user_id,
        species_id=row.species_id,
        category_code=categories.get(row.species_id) if row.species_id is not None else None,
        observed_at=row.observed_at,
        verified_at=row.verified_at,
        visibility=ContentVisibility(row.visibility),
        location=_public_location_of(
            row.location_visibility,
            latitude=row.public_latitude,
            longitude=row.public_longitude,
            public_altitude_m=row.public_altitude_m,
            grid_id=row.generalized_grid_id,
            grid_resolution=row.grid_resolution,
        ),
        media_id=row.media_id,
        is_deleted=row.deleted_at is not None,
        status=ObservationStatus(row.status),
    )


async def observation_cards(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, ObservationCard]:
    """:class:`ObservationCard` of the existing observations among ``ids``
    (deleted and unverified ones included: callers filter on ``is_deleted``,
    ``status`` and ``visibility``)."""
    wanted = list(set(ids))
    if not wanted:
        return {}
    rows = (await session.execute(_OBSERVATION_CARDS, {"observation_ids": wanted})).all()
    categories = await _categories_of(session, rows)
    return {row.id: _observation_card(row, categories) for row in rows}


SpeciesBriefsLoader = Callable[
    [AsyncSession, Iterable[uuid.UUID]], Awaitable[Mapping[uuid.UUID, species_service.SpeciesBrief]]
]


async def observation_cards_with_species(
    session: AsyncSession,
    ids: Iterable[uuid.UUID],
    *,
    species_briefs: SpeciesBriefsLoader = species_service.get_species_briefs,
) -> tuple[dict[uuid.UUID, ObservationCard], Mapping[uuid.UUID, species_service.SpeciesBrief]]:
    """:func:`observation_cards` and the species briefs of their species: the
    cards' categories come from the briefs, so a caller that renders the species
    too (feed pages) needs no third query. ``species_briefs`` loads the briefs
    (``species.service.get_species_briefs`` unless the caller keeps its own copies
    for display)."""
    wanted = list(set(ids))
    if not wanted:
        return {}, {}
    rows = (await session.execute(_OBSERVATION_CARDS, {"observation_ids": wanted})).all()
    species = await species_briefs(
        session, {row.species_id for row in rows if row.species_id is not None}
    )
    categories = {species_id: brief.category_code for species_id, brief in species.items()}
    return {row.id: _observation_card(row, categories) for row in rows}, species


async def cards_visible_to(
    session: AsyncSession, viewer: ViewerRelations, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, ObservationCard]:
    """:func:`observation_cards` restricted to what ``viewer`` may read
    (the rule of :func:`viewable_observation_ids`)."""
    cards = await observation_cards(session, ids)
    active = await _active_followed_owners(
        session, viewer, ((card.user_id, card.visibility) for card in cards.values())
    )
    return {
        observation_id: card
        for observation_id, card in cards.items()
        if _may_view(
            viewer=viewer,
            owner_id=card.user_id,
            status=card.status,
            visibility=card.visibility,
            deleted=card.is_deleted,
            owner_active=active.__contains__,
        )
    }


def _readable_by(viewer: ViewerRelations) -> sa.ColumnElement[bool]:
    """SQL form of the content part of :func:`_may_view` for verified, live rows:
    the viewer's own, or not block-related and public, or followers-only of an
    accepted followee (the observer's activity is checked separately)."""
    shared = sa.or_(
        Observation.visibility == ContentVisibility.PUBLIC,
        sa.and_(
            Observation.visibility == ContentVisibility.FOLLOWERS,
            Observation.user_id == sa.any_(_uuid_array(viewer.followee_ids)),
        ),
    )
    if viewer.blocked_ids:
        shared = sa.and_(shared, Observation.user_id != sa.all_(_uuid_array(viewer.blocked_ids)))
    if viewer.user_id is None:
        return shared
    return sa.or_(Observation.user_id == viewer.user_id, shared)


def _uuid_array(ids: Iterable[uuid.UUID]) -> sa.BindParameter[Any]:
    return sa.bindparam(None, sorted(ids), type_=ARRAY(PG_UUID(as_uuid=True)))


async def list_species_observations(
    session: AsyncSession,
    species_id: uuid.UUID,
    *,
    viewer: ViewerRelations,
    limit: int,
    codec: CursorCodec,
    cursor: str | None = None,
) -> tuple[list[ObservationCard], str | None]:
    """The verified observations of ``species_id`` that ``viewer`` may read, newest
    verification first (``verified_at DESC, id DESC``, cursor scope
    :data:`SPECIES_CURSOR_SCOPE`).

    The rule of :func:`viewable_observation_ids` in SQL (verified, live, the
    viewer's own, or public, or followers-only of an accepted followee, never
    block-related), and only observers whose account is active (the viewer's
    own rows always). One query per scan round plus one for the observers'
    status; a round only tops up rows dropped for an inactive observer, at most
    :data:`SPECIES_SCAN_ROUNDS` rounds, so a page may be shorter than ``limit``
    while ``next_cursor`` is set. A tampered or foreign cursor is 422
    ``invalid_cursor``.
    """
    position = codec.decode_optional(
        cursor, scope=SPECIES_CURSOR_SCOPE, types=(datetime, uuid.UUID)
    )
    conditions = [
        Observation.species_id == species_id,
        *_verified_live(),
        Observation.verified_at.is_not(None),
        _readable_by(viewer),
    ]
    key = (Observation.verified_at.expression, Observation.id.expression)
    kept: list[Any] = []
    more = True
    for _ in range(SPECIES_SCAN_ROUNDS):
        wanted = limit - len(kept)
        query = _OBSERVATION_CARD_COLUMNS.where(*conditions)
        if position is not None:
            query = query.where(keyset_condition(key, position, descending=True))
        rows = (
            await session.execute(
                query.order_by(Observation.verified_at.desc(), Observation.id.desc()).limit(
                    wanted + 1
                )
            )
        ).all()
        more = len(rows) > wanted
        taken = rows[:wanted]
        others = {row.user_id for row in taken if not viewer.is_self(row.user_id)}
        active = await auth_service.active_user_ids(session, others) if others else set()
        for row in taken:
            position = (row.verified_at, row.id)
            if viewer.is_self(row.user_id) or row.user_id in active:
                kept.append(row)
        if not more or len(kept) >= limit:
            break
    categories = await _categories_of(session, kept)
    cards = [_observation_card(row, categories) for row in kept]
    next_cursor = (
        codec.encode(SPECIES_CURSOR_SCOPE, list(position))
        if more and position is not None
        else None
    )
    return cards, next_cursor


def _public_content() -> list[sa.ColumnElement[bool]]:
    return [*_verified_live(), Observation.visibility == ContentVisibility.PUBLIC]


_PUBLIC_OBSERVATION_IDS: Final = sa.select(Observation.id).where(
    Observation.id == sa.any_(uuid_array_param("observation_ids")), *_public_content()
)


async def public_observation_ids(session: AsyncSession, ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """The ids among ``ids`` of verified, non-deleted, content-public observations."""
    wanted = list(set(ids))
    if not wanted:
        return set()
    rows = await session.scalars(_PUBLIC_OBSERVATION_IDS, {"observation_ids": wanted})
    return set(rows)


async def public_observation_media_ids(
    session: AsyncSession, media_ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """The media ids among ``media_ids`` that are the photo of a verified,
    non-deleted, content-public observation (covers and galleries)."""
    wanted = set(media_ids)
    if not wanted:
        return set()
    rows = await session.scalars(
        sa.select(Observation.media_id).where(
            uuid_in(Observation.media_id, wanted), *_public_content()
        )
    )
    return set(rows)


@dataclass(frozen=True, slots=True)
class PublicPhotoOwner:
    """The verified, live, content-public observation a photo belongs to."""

    observation_id: uuid.UUID
    user_id: uuid.UUID


async def public_photo_owners(
    session: AsyncSession, media_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, PublicPhotoOwner]:
    """For the media among ``media_ids`` that are the photo of a verified, non-deleted,
    content-public observation: that observation and its observer (event galleries
    credit them). Other media are absent."""
    wanted = set(media_ids)
    if not wanted:
        return {}
    rows = await session.execute(
        sa.select(Observation.media_id, Observation.id, Observation.user_id).where(
            uuid_in(Observation.media_id, wanted), *_public_content()
        )
    )
    return {
        row.media_id: PublicPhotoOwner(observation_id=row.id, user_id=row.user_id) for row in rows
    }


# --- Visibility changes (Phase 4) -----------------------------------------------


@dataclass(frozen=True, slots=True)
class VisibilityChange:
    """Result of :func:`change_visibility`.

    ``changed``: the stored visibility changed and
    ``observation.visibility_changed`` was recorded. ``media_target_changed``:
    the bucket the photo derivatives belong in
    (:func:`desired_media_visibility`) changed; the caller then runs
    :func:`sync_media_visibility` after the commit.
    """

    observation: Observation
    changed: bool
    media_target_changed: bool


def _media_target(observation: Observation) -> ContentVisibility:
    return desired_media_visibility(
        status=ObservationStatus(observation.status),
        visibility=ContentVisibility(observation.visibility),
        deleted=observation.deleted_at is not None,
    )


def _request_location(
    observation: Observation, requested: LocationVisibility, *, geo: GeoSettings
) -> bool:
    """Ask for ``requested`` and re-generalise the public location; whether it changed.

    The platform may hide more than asked: a sensitive (or not yet verified,
    fail closed) observation asked to be ``exact`` stays ``generalized``.
    """
    if LocationVisibility(observation.requested_location_visibility) is requested:
        return False
    observation.requested_location_visibility = requested
    regeneralize(observation, sensitive=observation.is_location_sensitive, geo=geo)
    return True


async def change_visibility(
    session: AsyncSession,
    observation_id: uuid.UUID,
    *,
    user_id: uuid.UUID,
    visibility: ContentVisibility | None,
    location_visibility: LocationVisibility | None,
    geo: GeoSettings,
    now: datetime,
) -> VisibilityChange:
    """``PATCH /observations/{id}``: change the owner's content and/or location visibility.

    Locks the caller's observation ``FOR UPDATE`` (the lock of deletion,
    finalisation and expert decisions; the raw point is loaded only when the
    location changes); another user's, unknown or deleted: 404
    ``observation_not_found``. The location is re-generalised from the raw
    point with the stored sensitivity. When anything changed, the ORM bumps
    ``version_id`` (a concurrent expert decision fails with ``stale_version``)
    and ``observation.visibility_changed`` is recorded. The caller commits.
    """
    observation = await lock_own_observation(
        session, observation_id, user_id=user_id, with_location=location_visibility is not None
    )
    if observation.deleted_at is not None:
        raise ObservationNotFoundError
    target_before = _media_target(observation)
    changed = False
    if location_visibility is not None:
        changed = _request_location(observation, LocationVisibility(location_visibility), geo=geo)
    if visibility is not None and ContentVisibility(observation.visibility) is not visibility:
        observation.visibility = visibility
        changed = True
    if changed:
        record_event(
            session,
            ObservationVisibilityChanged(
                observation_id=observation.id, user_id=observation.user_id, changed_at=now
            ),
        )
        await session.flush()
        logger.info(
            "observation_visibility_changed",
            observation_id=str(observation.id),
            visibility=ContentVisibility(observation.visibility).value,
            location_visibility=LocationVisibility(observation.location_visibility).value,
        )
    return VisibilityChange(
        observation=observation,
        changed=changed,
        media_target_changed=_media_target(observation) is not target_before,
    )


@dataclass(frozen=True, slots=True)
class PreferenceBatch:
    """One batch of :func:`apply_location_preference`.

    ``changed``: observations re-generalised; ``last_id``: the last observation
    of the batch (the next batch starts after it), ``None`` when nothing was left.
    """

    changed: int
    last_id: uuid.UUID | None


async def apply_location_preference(
    session: AsyncSession,
    user_id: uuid.UUID,
    preference: LocationVisibility,
    *,
    after: uuid.UUID | None,
    limit: int,
    geo: GeoSettings,
    now: datetime,
) -> PreferenceBatch:
    """Apply ``preference`` to the next live observations of the user (decision D50).

    Locks, in id order and ``FOR UPDATE``, at most ``limit`` live observations
    after ``after`` whose requested location visibility differs from
    ``preference``, re-generalises each one and records one
    ``observation.visibility_changed`` per observation. Rows that already
    follow the preference are not touched, so a rerun is a no-op for what is
    done. The caller commits each batch and continues after ``last_id`` until
    it is ``None``.
    """
    query = (
        sa.select(Observation)
        .where(
            Observation.user_id == user_id,
            Observation.deleted_at.is_(None),
            Observation.requested_location_visibility != preference,
        )
        .order_by(Observation.id)
        .limit(limit)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if after is not None:
        query = query.where(Observation.id > after)
    observations: list[Observation] = list(await session.scalars(_with_raw_location(query)))
    changed = 0
    for observation in observations:
        # The row lock re-checked the predicate, but the requested value may have
        # changed to the preference while this batch waited for it.
        if not _request_location(observation, preference, geo=geo):
            continue
        record_event(
            session,
            ObservationVisibilityChanged(
                observation_id=observation.id, user_id=observation.user_id, changed_at=now
            ),
        )
        changed += 1
    if changed:
        await session.flush()
    return PreferenceBatch(changed=changed, last_id=observations[-1].id if observations else None)


# --- Account erasure (Phase 4) ---------------------------------------------------

_UNFINISHED_STATUSES: Final = (
    ObservationStatus.PENDING,
    ObservationStatus.PROCESSING,
    ObservationStatus.EXPERT_REVIEW,
)


def _retained() -> sa.ColumnElement[bool]:
    """What survives an account's erasure (decision D49): verified, live and content public."""
    return sa.and_(
        Observation.status == ObservationStatus.VERIFIED,
        Observation.deleted_at.is_(None),
        Observation.visibility == ContentVisibility.PUBLIC,
    )


async def stop_unfinished_observations(
    session: AsyncSession, user_id: uuid.UUID, *, now: datetime
) -> int:
    """Account deletion, transaction 1: soft-delete the user's unfinished observations.

    The live ``pending``, ``processing`` and ``expert_review`` rows are locked
    ``FOR UPDATE`` in id order and get ``deleted_at = now`` through the ORM
    (``version_id`` bump): the verification pipeline and the review endpoints
    discard deleted rows. No event is recorded (no projection holds
    unverified observations). Returns how many were stopped.
    """
    observations = list(
        await session.scalars(
            sa.select(Observation)
            .where(
                Observation.user_id == user_id,
                Observation.deleted_at.is_(None),
                Observation.status.in_(_UNFINISHED_STATUSES),
            )
            .order_by(Observation.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    for observation in observations:
        observation.deleted_at = now
    if observations:
        await session.flush()
    return len(observations)


async def purgeable_observation_ids(
    session: AsyncSession, user_id: uuid.UUID, *, limit: int
) -> list[uuid.UUID]:
    """At most ``limit`` observations of a deleted user that the erasure removes.

    Everything except verified, live, content-public observations (decision
    D49), soft-deleted ones included. The rows are locked ``FOR UPDATE`` in id
    order, so projection consumers (``FOR SHARE``) finish first or see them
    gone.
    """
    rows = await session.scalars(
        sa.select(Observation.id)
        .where(Observation.user_id == user_id, sa.not_(_retained()))
        .order_by(Observation.id)
        .limit(limit)
        .with_for_update()
    )
    return list(rows)


async def hard_delete_observations(
    session: AsyncSession, user_id: uuid.UUID, ids: Sequence[uuid.UUID]
) -> list[uuid.UUID]:
    """Delete the user's observations among ``ids``; returns their media ids.

    Verification logs, journal entries, heatmap contributions, contest
    entries and share posts cascade; other observations' ``duplicate_of_id``
    and direct messages' observation cards become NULL. The caller removed
    the heatmap contributions first (counts recomputed) and discards the
    returned media.
    """
    if not ids:
        return []
    rows = await session.scalars(
        sa.delete(Observation)
        .where(Observation.user_id == user_id, uuid_in(Observation.id, ids))
        .returning(Observation.media_id)
        .execution_options(synchronize_session=False)
    )
    return list(rows)


async def anonymize_retained_observations(
    session: AsyncSession, user_id: uuid.UUID, *, limit: int
) -> list[uuid.UUID]:
    """Wipe the free text of at most ``limit`` retained observations of a deleted user.

    ``note`` and ``last_verification_error`` become NULL (``version_id + 1``);
    ``user_id`` keeps pointing at the tombstone. Returns the media ids of the
    changed rows (their originals are purged by the media step); an empty
    list means nothing is left.
    """
    victims = (
        sa.select(Observation.id)
        .where(
            Observation.user_id == user_id,
            _retained(),
            sa.or_(Observation.note.is_not(None), Observation.last_verification_error.is_not(None)),
        )
        .order_by(Observation.id)
        .limit(limit)
        .with_for_update()
        .scalar_subquery()
    )
    rows = await session.scalars(
        sa.update(Observation)
        .where(Observation.id.in_(victims))
        .values(
            note=None,
            last_verification_error=None,
            version_id=Observation.version_id + 1,
            updated_at=sa.func.now(),
        )
        .returning(Observation.media_id)
        .execution_options(synchronize_session=False)
    )
    return list(rows)


async def observation_media_ids(
    session: AsyncSession, media_ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """The ids among ``media_ids`` that are the photo of an observation (deleted or not)."""
    wanted = list(set(media_ids))
    if not wanted:
        return set()
    return set(
        await session.scalars(
            sa.select(Observation.media_id).where(uuid_in(Observation.media_id, wanted))
        )
    )
