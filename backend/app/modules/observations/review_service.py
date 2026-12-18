"""Expert review use cases: scope, queue, the decision screen's data and decisions.

Observations the automatic verification could not decide wait in
``expert_review`` until an expert (permission ``observation:review``)
approves, corrects and approves, or rejects them: queue -> open -> decide,
three calls at most (FOG-7). Services receive an
:class:`~sqlalchemy.ext.asyncio.AsyncSession` and never commit; the router
owns the transaction boundaries.

Scope (one predicate for queue, detail and decision)
----------------------------------------------------
``status = 'expert_review' AND deleted_at IS NULL AND (category_code IS NULL
OR category_code IN <the expert's specialties>)``, and the observation is not
the expert's own (:func:`scope_condition`). An expert without specialties
therefore sees only uncategorised observations (fail closed: revoking a
specialty can only narrow access). Anything outside the scope is 404
``observation_not_found``; an observation inside the scope that belongs to
the expert is 403 ``own_observation``; the queue leaves it out.

Location shown to experts (:func:`expert_location`)
---------------------------------------------------
When the observation is location sensitive, has no species yet (true for
every ``expert_review`` row) or its location is ``hidden``, experts get only
the H3 cell at resolution 6 (the parent cell if the stored one is finer) and
its centre. Otherwise they get exactly the public representation
(:func:`app.modules.observations.service.public_location`). Never the raw
point, the GPS altitude, EXIF or the original upload: the raw columns are
read only inside the decision transaction, to re-generalise the location.

Decisions (:func:`decide`)
--------------------------
The scope check runs on the committed row (404/403), then the row is locked
``FOR UPDATE`` and read again: no longer ``expert_review`` (decided by
another expert meanwhile) is 409 ``not_reviewable``; a ``version_id`` other
than the expert's (e.g. deleted by its owner meanwhile) or a
``StaleDataError`` at flush is 409 ``stale_version``. ``approve`` decides the
stored predicted species, else the user's suggestion (neither: 422
``species_required``); ``correct_and_approve`` the given species; the species
must be an active encyclopedia entry (422 ``unknown_species``) of a category
among the expert's specialties (422 ``species_outside_specialty``: an expert
can review an uncategorised or misfiled observation but confirms only species
of their own field; another expert decides it otherwise). In the same
transaction: status, species, deciding expert, ``verification_method =
expert``, the sensitivity snapshot (the species' for a verification, True
for a rejection: fail closed) with the location re-generalised from the raw
point and the requested visibility, a ``verification_logs`` row of step
``expert_decision`` and the ``observation.verified`` /
``observation.rejected`` outbox event. The router then commits, schedules a
relay kick and moves the photo's derivatives
(:func:`app.modules.observations.verification.pipeline.sync_media_visibility`).

Duplicate copies (:func:`settle_duplicate_copies`)
--------------------------------------------------
An observation reaches expert review with the reason ``duplicate_conflict``
when a *later* observation with a copy of its photo had already passed its
own duplicate check (``verified`` or ``expert_review``) before this photo
was processed. Approving (or correcting and approving) the earlier one makes
it the original, so in the same transaction every later copy its latest
non-error ``duplicate_check`` row names as a conflict (``conflict: true``;
ignored matches never count) is settled, provided it is still not deleted:

* ``verified`` -> revoked: ``rejected`` with ``rejection_reason =
  duplicate``, ``duplicate_of_id`` = the original, no species and no
  ``verified_at`` any more (the state a duplicate rejected by the pipeline
  has), decided by the expert, and ``observation.verification_revoked``;
* ``expert_review`` -> rejected the same way with ``observation.rejected``
  (it was never verified);
* any other state (already rejected, say) is left alone.

Both write a ``verification_logs`` row of step ``expert_decision``
(``rule_name = "duplicate_revocation"``, outcome ``failed``, details
``{"action": "revoke", "original_observation_id", "species_id",
"previous_status"}``, ``actor_id`` = the expert) and re-generalise the
location fail closed (sensitive). The copies' events name the original's
decision event as their causation. A rejection of the original settles
nothing. The conflict list is read from the latest ``duplicate_check`` row
rather than gated on the aggregate's reasons, so a copy is also settled
when a later rule of the last attempt failed and the aggregate recorded
only ``retries_exhausted``.

Locking: the original is locked first (above), then the copies in one
``SELECT ... ORDER BY created_at, id FOR UPDATE``, restricted to rows after
the original in ``(created_at, id)``. The duplicate check orders copies by
``(created_at, id)`` too, so every decision locks rows in one global order
(its own row first, then strictly later ones; every other writer locks a
single observation row) and two decisions can never wait for each other in
a cycle; a decision on a copy that is in progress simply finishes first,
and the copy is then settled by its new state.
"""

from __future__ import annotations

import math
import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import GeoSettings
from app.core.enums import LocationVisibility
from app.core.errors import ConflictError, PermissionDeniedError, ValidationError
from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION
from app.core.logging import redact_sensitive_text
from app.core.orm import SENSITIVE_COLUMN_NAMES
from app.core.pagination import CursorCodec, keyset_condition, paginate
from app.events.events import (
    DomainEvent,
    ObservationRejected,
    ObservationVerificationRevoked,
    ObservationVerified,
)
from app.events.outbox import record_event
from app.modules.auth import service as auth_service
from app.modules.media import dedup
from app.modules.media.enums import MediaPurpose
from app.modules.observations.enums import (
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationMethod,
    VerificationStep,
)
from app.modules.observations.geo import cell_center, cell_resolution, cell_to_str, parent_cell
from app.modules.observations.models import Observation, VerificationLog
from app.modules.observations.service import (
    ObservationNotFoundError,
    PublicLocation,
    public_location,
)
from app.modules.observations.verification.pipeline import regeneralize
from app.modules.species import service as species_service

# Cursor scope of ``GET /review/queue`` (sort key: created_at, id; oldest first).
QUEUE_CURSOR_SCOPE: Final = "review.queue"
# The finest cell experts see of a sensitive, unidentified or hidden location.
EXPERT_REGION_RESOLUTION: Final = MAX_SENSITIVE_H3_RESOLUTION
# Number of visually similar images on the decision screen.
SIMILAR_LIMIT: Final = 3
COMMENT_MAX_LENGTH: Final = 1000
EXPERT_DECISION_RULE: Final = "expert_decision"
EXPERT_DECISION_VERSION: Final = "1"
# Log rows of later copies settled by the approval of their original.
DUPLICATE_REVOCATION_RULE: Final = "duplicate_revocation"
DUPLICATE_REVOCATION_VERSION: Final = "1"
DUPLICATE_REVOCATION_ACTION: Final = "revoke"
# Steps the queue summarises (their last non-error row).
QUEUE_SUMMARY_STEPS: Final = (VerificationStep.AGGREGATE, VerificationStep.VISUAL_RECOGNITION)
# Keys removed from log details before experts see them (exact match, any
# case): anything that could carry a position finer than the region, plus
# the sensitive column names. Built-in rules never write them; plugin rules
# are not trusted to follow the convention.
HIDDEN_DETAIL_KEYS: Final = frozenset(
    {
        *SENSITIVE_COLUMN_NAMES,
        "altitude",
        "cell",
        "coordinates",
        "generalized_grid_id",
        "geom",
        "geometry",
        "gps",
        "grid_id",
        "h3",
        "lat",
        "latitude",
        "lng",
        "location",
        "location_cell",
        "lon",
        "longitude",
        "point",
        "raw_point",
        "wkt",
    }
)
# Object keys of originals (``ingested/``, ``uploads/``) may carry EXIF GPS.
ORIGINAL_KEY_MARKERS: Final = ("ingested/", "uploads/")
MAX_DETAILS_DEPTH: Final = 16
_SIMILARITY_DECIMALS: Final = 4


# --- Errors ---------------------------------------------------------------------


class OwnObservationError(PermissionDeniedError):
    """Experts never review their own observations."""

    default_code = "own_observation"
    default_detail = "Experts cannot review their own observations."


class NotReviewableError(ConflictError):
    """The observation was decided while the expert was looking at it."""

    default_code = "not_reviewable"
    default_detail = "The observation is no longer waiting for a review."


class StaleVersionError(ConflictError):
    """The observation changed since the expert opened it (optimistic lock)."""

    default_code = "stale_version"
    default_detail = "The observation has changed; reload it before deciding."


class SpeciesRequiredError(ValidationError):
    default_code = "species_required"
    default_detail = (
        "There is no predicted or suggested species to approve; use correct_and_approve."
    )


class DecisionSpeciesError(ValidationError):
    """The decided species is unknown or retired from the encyclopedia."""

    default_code = "unknown_species"
    default_detail = "The species is not an active encyclopedia entry."


class SpeciesOutsideSpecialtyError(ValidationError):
    """Experts confirm only species of the categories they are specialised in."""

    default_code = "species_outside_specialty"
    default_detail = "The species belongs to a category outside your specialties."


class RejectionReasonRequiredError(ValidationError):
    default_code = "rejection_reason_required"
    default_detail = "A rejection needs a rejection reason."


# --- Scope ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReviewScope:
    """The reviewing expert and the categories they may review."""

    user_id: uuid.UUID
    specialties: frozenset[str]


async def load_scope(session: AsyncSession, user_id: uuid.UUID) -> ReviewScope:
    """The review scope of ``user_id`` (their ``expert_specialties``)."""
    return ReviewScope(user_id, await auth_service.get_expert_specialties(session, user_id))


def scope_condition(scope: ReviewScope, *, include_own: bool = False) -> sa.ColumnElement[bool]:
    """The review scope predicate (module docstring); ``include_own`` drops the owner clause."""
    uncategorised = Observation.category_code.is_(None)
    category = (
        sa.or_(uncategorised, Observation.category_code.in_(sorted(scope.specialties)))
        if scope.specialties
        else uncategorised
    )
    clauses = [
        Observation.status == ObservationStatus.EXPERT_REVIEW,
        Observation.deleted_at.is_(None),
        category,
    ]
    if not include_own:
        clauses.append(Observation.user_id != scope.user_id)
    return sa.and_(*clauses)


async def list_queue(
    session: AsyncSession,
    scope: ReviewScope,
    *,
    category: str | None,
    limit: int,
    codec: CursorCodec,
    cursor: str | None = None,
) -> tuple[list[Observation], str | None]:
    """Observations in ``scope`` (optionally of one category), oldest first.

    Keyset pagination over ``(created_at, id)`` with the cursor scope
    :data:`QUEUE_CURSOR_SCOPE`; a tampered or foreign cursor is 422
    ``invalid_cursor``.
    """
    after = codec.decode_optional(cursor, scope=QUEUE_CURSOR_SCOPE, types=(datetime, uuid.UUID))
    query = sa.select(Observation).where(scope_condition(scope))
    if category is not None:
        query = query.where(Observation.category_code == category)
    if after is not None:
        query = query.where(
            keyset_condition((Observation.created_at.expression, Observation.id.expression), after)
        )
    query = query.order_by(Observation.created_at, Observation.id).limit(limit + 1)
    rows = (await session.scalars(query)).all()
    return paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=QUEUE_CURSOR_SCOPE,
        key=lambda observation: (observation.created_at, observation.id),
    )


async def get_reviewable(
    session: AsyncSession, scope: ReviewScope, observation_id: uuid.UUID
) -> Observation:
    """The observation if it is in ``scope``; 404 otherwise, 403 for the expert's own."""
    observation: Observation | None = await session.scalar(
        sa.select(Observation)
        .where(Observation.id == observation_id, scope_condition(scope, include_own=True))
        .execution_options(populate_existing=True)
    )
    if observation is None:
        raise ObservationNotFoundError
    if observation.user_id == scope.user_id:
        raise OwnObservationError
    return observation


# --- Verification trail ---------------------------------------------------------


async def load_trail(session: AsyncSession, observation_id: uuid.UUID) -> list[VerificationLog]:
    """Every ``verification_logs`` row of the observation, ordered by ``(attempt, seq)``."""
    rows = await session.scalars(
        sa.select(VerificationLog)
        .where(VerificationLog.observation_id == observation_id)
        .order_by(VerificationLog.attempt, VerificationLog.seq)
    )
    return list(rows)


def latest_results(logs: Iterable[VerificationLog]) -> dict[VerificationStep, VerificationLog]:
    """The last row of every step by ``(attempt, seq)``, ignoring ERROR rows."""
    latest: dict[VerificationStep, VerificationLog] = {}
    for log in logs:
        if log.outcome is StepOutcome.ERROR:
            continue
        current = latest.get(log.step)
        if current is None or (log.attempt, log.seq) > (current.attempt, current.seq):
            latest[log.step] = log
    return latest


def latest_rule_result(logs: Iterable[VerificationLog], rule_name: str) -> VerificationLog | None:
    """The last non-ERROR row of the rule ``rule_name`` by ``(attempt, seq)``.

    For the summaries of one rule where several rules log under the same step
    (``habitat_match`` and ``location_consistency`` both use the habitat step).
    """
    latest: VerificationLog | None = None
    for log in logs:
        if log.rule_name != rule_name or log.outcome is StepOutcome.ERROR:
            continue
        if latest is None or (log.attempt, log.seq) > (latest.attempt, latest.seq):
            latest = log
    return latest


async def latest_results_of(
    session: AsyncSession,
    observation_ids: Collection[uuid.UUID],
    steps: Iterable[VerificationStep],
) -> dict[uuid.UUID, dict[VerificationStep, VerificationLog]]:
    """:func:`latest_results` of ``steps`` for many observations (one query)."""
    if not observation_ids:
        return {}
    rows = await session.scalars(
        sa.select(VerificationLog)
        .where(
            VerificationLog.observation_id.in_(set(observation_ids)),
            VerificationLog.step.in_(list(steps)),
            VerificationLog.outcome != StepOutcome.ERROR,
        )
        .ext(distinct_on(VerificationLog.observation_id, VerificationLog.step))
        .order_by(
            VerificationLog.observation_id,
            VerificationLog.step,
            VerificationLog.attempt.desc(),
            VerificationLog.seq.desc(),
        )
    )
    result: defaultdict[uuid.UUID, dict[VerificationStep, VerificationLog]] = defaultdict(dict)
    for log in rows:
        result[log.observation_id][log.step] = log
    return dict(result)


async def latest_rule_results_of(
    session: AsyncSession, observation_ids: Collection[uuid.UUID], rule_name: str
) -> dict[uuid.UUID, VerificationLog]:
    """:func:`latest_rule_result` of ``rule_name`` for many observations (one query)."""
    if not observation_ids:
        return {}
    rows = await session.scalars(
        sa.select(VerificationLog)
        .where(
            VerificationLog.observation_id.in_(set(observation_ids)),
            VerificationLog.rule_name == rule_name,
            VerificationLog.outcome != StepOutcome.ERROR,
        )
        .ext(distinct_on(VerificationLog.observation_id))
        .order_by(
            VerificationLog.observation_id,
            VerificationLog.attempt.desc(),
            VerificationLog.seq.desc(),
        )
    )
    return {log.observation_id: log for log in rows}


def _mentions_original(text: str) -> bool:
    return any(marker in text for marker in ORIGINAL_KEY_MARKERS)


def _sanitized(value: Any, depth: int) -> Any:
    if depth > MAX_DETAILS_DEPTH:
        return None
    if isinstance(value, Mapping):
        return {
            str(key): _sanitized(item, depth + 1)
            for key, item in value.items()
            if str(key).lower() not in HIDDEN_DETAIL_KEYS and not _mentions_original(str(key))
        }
    if isinstance(value, list | tuple):
        return [_sanitized(item, depth + 1) for item in value]
    keep = (
        value is None
        or isinstance(value, bool | int)
        or (isinstance(value, float) and math.isfinite(value))
        or (isinstance(value, str) and not _mentions_original(value))
    )
    return value if keep else None


def sanitize_details(details: Mapping[str, Any] | None) -> dict[str, Any]:
    """Log details as experts may see them.

    Keys in :data:`HIDDEN_DETAIL_KEYS` are dropped (at any depth), strings
    referring to an original upload become ``null``, nesting is cut at
    :data:`MAX_DETAILS_DEPTH` levels and only plain JSON values remain.
    """
    cleaned = _sanitized(details or {}, 0)
    return cleaned if isinstance(cleaned, dict) else {}


def sanitize_text(text: str | None) -> str | None:
    """A log explanation as experts may see it (``null`` if it names an original)."""
    if text is None or _mentions_original(text):
        return None
    return text


# --- Reading the summaries --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PredictionView:
    """One classifier prediction recorded by the visual recognition step."""

    species_id: uuid.UUID | None
    scientific_name: str | None
    confidence: float


@dataclass(frozen=True, slots=True)
class HabitatView:
    """The recorded habitat match: inside the range and the distance in whole km."""

    outcome: StepOutcome
    score: float | None
    explanation: str | None
    species_id: uuid.UUID | None
    inside: bool | None
    distance_km: int | None
    in_season: bool | None


@dataclass(frozen=True, slots=True)
class ExternalReferenceView:
    """The recorded external reference check."""

    outcome: StepOutcome
    score: float | None
    explanation: str | None
    source: str | None
    matched: bool | None


def _uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _optional_bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _optional_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def review_reasons(aggregate: VerificationLog | None) -> list[str]:
    """The review reasons the pipeline recorded in its aggregate row (``[]`` if none)."""
    if aggregate is None:
        return []
    reasons = aggregate.details.get("reasons")
    if not isinstance(reasons, list):
        return []
    return [reason for reason in reasons if isinstance(reason, str) and reason]


def predictions_of(log: VerificationLog | None) -> list[PredictionView]:
    """The predictions of a visual recognition row, best first (malformed entries skipped)."""
    if log is None:
        return []
    raw = log.details.get("predictions")
    if not isinstance(raw, list):
        return []
    predictions: list[PredictionView] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        confidence = _finite_number(item.get("confidence"))
        species_id = _uuid(item.get("species_id"))
        name = _optional_str(item.get("scientific_name"))
        if confidence is None or not 0.0 <= confidence <= 1.0 or (species_id is None and not name):
            continue
        predictions.append(PredictionView(species_id, name, confidence))
    return predictions


def predicted_confidence(observation: Observation, log: VerificationLog | None) -> float | None:
    """The classifier's confidence for the stored predicted species.

    The top prediction's confidence of the visual recognition row that
    resolved to ``observation.predicted_species_id``; ``None`` when there is
    no predicted species or the row resolved to another one.
    """
    if log is None or observation.predicted_species_id is None:
        return None
    if _uuid(log.details.get("predicted_species_id")) != observation.predicted_species_id:
        return None
    predictions = predictions_of(log)
    return predictions[0].confidence if predictions else None


def habitat_of(log: VerificationLog | None) -> HabitatView | None:
    """The habitat match summary of a ``habitat_match`` row."""
    if log is None:
        return None
    details = log.details
    return HabitatView(
        outcome=log.outcome,
        score=log.score,
        explanation=sanitize_text(log.explanation),
        species_id=_uuid(details.get("species_id")),
        inside=_optional_bool(details.get("inside")),
        distance_km=_whole_km(details.get("distance_km")),
        in_season=_optional_bool(details.get("in_season")),
    )


def _whole_km(value: Any) -> int | None:
    if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
        return round(value)
    return None


def exif_distance_of(log: VerificationLog | None) -> int | None:
    """The rounded distance (km) a ``location_consistency`` row measured between the
    photo's EXIF GPS position and the submitted point; ``None`` when it measured none."""
    if log is None or log.outcome not in {StepOutcome.PASSED, StepOutcome.FAILED}:
        return None
    return _whole_km(log.details.get("distance_km"))


def external_reference_of(log: VerificationLog | None) -> ExternalReferenceView | None:
    """The external reference summary of an ``external_reference`` row."""
    if log is None:
        return None
    return ExternalReferenceView(
        outcome=log.outcome,
        score=log.score,
        explanation=sanitize_text(log.explanation),
        source=_optional_str(log.details.get("source")),
        matched=_optional_bool(log.details.get("matched")),
    )


# --- Location -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ExpertRegion:
    """An H3 cell (hex string) at resolution 6 or coarser and its centre."""

    cell: str
    resolution: int
    latitude: float
    longitude: float


def shows_region_only(observation: Observation) -> bool:
    """Whether experts see only the region: sensitive, no species yet, or hidden."""
    return (
        observation.is_location_sensitive
        or observation.species_id is None
        or LocationVisibility(observation.location_visibility) is LocationVisibility.HIDDEN
    )


def expert_location(observation: Observation) -> ExpertRegion | PublicLocation:
    """What experts see of the location (never the raw point, see the module docstring):
    the res-6 region, or exactly the public representation."""
    if not shows_region_only(observation):
        return public_location(observation)
    cell = parent_cell(observation.generalized_grid_id, EXPERT_REGION_RESOLUTION)
    latitude, longitude = cell_center(cell)
    return ExpertRegion(
        cell=cell_to_str(cell),
        resolution=cell_resolution(cell),
        latitude=latitude,
        longitude=longitude,
    )


# --- Similar images ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SimilarObservation:
    """A visually similar image; for an observation photo, its observation's id and state."""

    purpose: MediaPurpose
    similarity: float | None
    phash_distance: int | None
    dhash_distance: int | None
    observation_id: uuid.UUID | None = None
    observation_status: ObservationStatus | None = None
    observation_deleted: bool | None = None


@dataclass(frozen=True, slots=True)
class _PhotoOwner:
    observation_id: uuid.UUID
    status: ObservationStatus
    deleted: bool


async def _observations_of_media(
    session: AsyncSession, media_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, _PhotoOwner]:
    if not media_ids:
        return {}
    rows = await session.execute(
        sa.select(
            Observation.media_id, Observation.id, Observation.status, Observation.deleted_at
        ).where(Observation.media_id.in_(set(media_ids)))
    )
    return {
        row.media_id: _PhotoOwner(row.id, row.status, row.deleted_at is not None) for row in rows
    }


def _rounded_similarity(similarity: float | None) -> float | None:
    return None if similarity is None else round(similarity, _SIMILARITY_DECIMALS)


async def similar_observations(
    session: AsyncSession, media_id: uuid.UUID, *, limit: int = SIMILAR_LIMIT
) -> list[SimilarObservation]:
    """The ``limit`` images most similar to ``media_id``
    (:func:`app.modules.media.dedup.find_similar`), with their observations."""
    similar = await dedup.find_similar(session, media_id, limit=limit)
    owners = await _observations_of_media(
        session, [item.media_id for item in similar if item.purpose is MediaPurpose.OBSERVATION]
    )
    result: list[SimilarObservation] = []
    for item in similar:
        owner = owners.get(item.media_id)
        result.append(
            SimilarObservation(
                purpose=item.purpose,
                similarity=_rounded_similarity(item.similarity),
                phash_distance=item.phash_distance,
                dhash_distance=item.dhash_distance,
                observation_id=owner.observation_id if owner is not None else None,
                observation_status=owner.status if owner is not None else None,
                observation_deleted=owner.deleted if owner is not None else None,
            )
        )
    return result


# --- Decisions ------------------------------------------------------------------


class ReviewAction(StrEnum):
    APPROVE = "approve"
    CORRECT_AND_APPROVE = "correct_and_approve"
    REJECT = "reject"


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionInput:
    """An expert's decision; ``version_id`` is the version the expert saw.

    ``comment`` must already be normalised (the request schema does it); it
    is redacted and cut to :data:`COMMENT_MAX_LENGTH` before it is stored.
    """

    action: ReviewAction
    version_id: int
    species_id: uuid.UUID | None = None
    rejection_reason: RejectionReason | None = None
    comment: str | None = field(default=None, repr=False)


class CopyAction(StrEnum):
    """What the approval of an original did to one of its later copies."""

    REVOKED = "revoked"  # it was verified: observation.verification_revoked
    REJECTED = "rejected"  # it was waiting in expert review: observation.rejected


@dataclass(frozen=True, slots=True)
class SettledCopy:
    """A later copy rejected as a duplicate of the approved original, and its event."""

    observation_id: uuid.UUID
    action: CopyAction
    event_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class DecisionOutcome:
    """The decided (flushed, not committed) observation, its species and its event.

    ``copies`` are the later copies the decision settled, in locking order
    (``created_at, id``); empty unless an approval had conflicting copies.
    """

    observation: Observation
    species: species_service.SpeciesBrief | None
    event_id: uuid.UUID
    copies: tuple[SettledCopy, ...] = ()


async def _lock_for_decision(
    session: AsyncSession, observation_id: uuid.UUID
) -> Observation | None:
    """The row locked ``FOR UPDATE`` and freshly read, raw columns included (re-generalisation)."""
    observation: Observation | None = await session.scalar(
        sa.select(Observation)
        .where(Observation.id == observation_id)
        .with_for_update()
        .options(undefer(Observation.raw_location), undefer(Observation.altitude_m))
        .execution_options(populate_existing=True)
    )
    return observation


async def _decided_species(
    session: AsyncSession, scope: ReviewScope, observation: Observation, data: DecisionInput
) -> species_service.SpeciesBrief:
    if data.action is ReviewAction.APPROVE:
        species_id = observation.predicted_species_id or observation.user_suggested_species_id
    else:
        species_id = data.species_id
    if species_id is None:
        raise SpeciesRequiredError
    species = await species_service.get_species_brief(session, species_id)
    if species is None or not species.is_active:
        raise DecisionSpeciesError
    if species.category_code not in scope.specialties:
        raise SpeciesOutsideSpecialtyError
    return species


async def _next_seq(session: AsyncSession, observation_id: uuid.UUID, attempt: int) -> int:
    """``1 + COALESCE(MAX(seq), -1)`` over the observation's rows of ``attempt``."""
    seq = await session.scalar(
        sa.select(sa.func.coalesce(sa.func.max(VerificationLog.seq), -1) + 1).where(
            VerificationLog.observation_id == observation_id, VerificationLog.attempt == attempt
        )
    )
    return int(seq or 0)


def _stored_comment(comment: str | None) -> str | None:
    if comment is None:
        return None
    text = redact_sensitive_text(comment.strip())[:COMMENT_MAX_LENGTH]
    return text or None


def _explanation(data: DecisionInput) -> str:
    if data.action is ReviewAction.APPROVE:
        return "approved by an expert"
    if data.action is ReviewAction.CORRECT_AND_APPROVE:
        return "species corrected and approved by an expert"
    reason = data.rejection_reason.value if data.rejection_reason is not None else "other"
    return f"rejected by an expert: {reason}"


def _str_or_none(value: uuid.UUID | None) -> str | None:
    return None if value is None else str(value)


def _apply_verification(
    observation: Observation,
    species: species_service.SpeciesBrief,
    *,
    expert_id: uuid.UUID,
    geo: GeoSettings,
    now: datetime,
) -> ObservationVerified:
    regeneralize(observation, sensitive=species.is_location_sensitive, geo=geo)
    observation.status = ObservationStatus.VERIFIED
    observation.species_id = species.id
    observation.verification_method = VerificationMethod.EXPERT
    observation.verified_by_id = expert_id
    observation.verified_at = now
    observation.rejection_reason = None
    # The automatic score belongs to the predicted species: it is passed on
    # only when the expert confirms that species.
    confidence = (
        observation.confidence_score if species.id == observation.predicted_species_id else None
    )
    return ObservationVerified(
        observation_id=observation.id,
        user_id=observation.user_id,
        species_id=species.id,
        category_code=species.category_code,
        verification_method=VerificationMethod.EXPERT.value,
        confidence_score=confidence,
        is_location_sensitive=observation.is_location_sensitive,
        observed_at=observation.observed_at,
        verified_at=now,
    )


def _apply_rejection(
    observation: Observation,
    reason: RejectionReason,
    *,
    expert_id: uuid.UUID,
    geo: GeoSettings,
) -> ObservationRejected:
    # Fail closed: a rejected observation keeps no species to be less private for.
    regeneralize(observation, sensitive=True, geo=geo)
    observation.status = ObservationStatus.REJECTED
    observation.rejection_reason = reason
    observation.verification_method = VerificationMethod.EXPERT
    observation.verified_by_id = expert_id
    return ObservationRejected(
        observation_id=observation.id,
        user_id=observation.user_id,
        rejection_reason=reason.value,
        verification_method=VerificationMethod.EXPERT.value,
    )


# --- Duplicate copies -------------------------------------------------------------


def conflicting_copy_ids(duplicate_check: VerificationLog | None) -> frozenset[uuid.UUID]:
    """The observations a ``duplicate_check`` row names as conflicting later copies.

    The matches of the built-in rule's details
    (:class:`app.modules.observations.verification.builtin_rules.DuplicateCheckRule`)
    with ``conflict: true``; counted, ignored (``ignored_reason`` set) and
    malformed matches never count.
    """
    if duplicate_check is None:
        return frozenset()
    matches = duplicate_check.details.get("matches")
    if not isinstance(matches, list):
        return frozenset()
    copies: set[uuid.UUID] = set()
    for match in matches:
        if (
            not isinstance(match, Mapping)
            or match.get("conflict") is not True
            or match.get("counted") is True
            or match.get("ignored_reason") is not None
        ):
            continue
        observation_id = _uuid(match.get("observation_id"))
        if observation_id is not None:
            copies.add(observation_id)
    return frozenset(copies)


def later_copies_statement(
    original: Observation, copy_ids: Collection[uuid.UUID]
) -> sa.Select[Observation]:
    """``copy_ids`` after ``original`` in ``(created_at, id)``, locked in that order.

    One statement: PostgreSQL sorts the rows first and locks them as it
    returns them (``LockRows`` above ``Sort``), so the locks are taken in
    the global order described in the module docstring. Raw columns are
    loaded for the re-generalisation.
    """
    return (
        sa.select(Observation)
        .where(
            Observation.id.in_(sorted(copy_ids)),
            keyset_condition(
                (Observation.created_at.expression, Observation.id.expression),
                (original.created_at, original.id),
            ),
        )
        .order_by(Observation.created_at, Observation.id)
        .with_for_update()
        .options(undefer(Observation.raw_location), undefer(Observation.altitude_m))
        .execution_options(populate_existing=True)
    )


def _revoke_copy(
    copy: Observation,
    original: Observation,
    *,
    expert_id: uuid.UUID,
    geo: GeoSettings,
    now: datetime,
) -> ObservationVerificationRevoked:
    species_id = copy.species_id
    if species_id is None:
        # ck_observations_verified_has_species makes this impossible.
        msg = "a verified observation without a species cannot be revoked"
        raise ValueError(msg)
    _apply_rejection(copy, RejectionReason.DUPLICATE, expert_id=expert_id, geo=geo)
    copy.duplicate_of_id = original.id
    # The state of a duplicate rejected by the pipeline: no identification.
    copy.species_id = None
    copy.verified_at = None
    return ObservationVerificationRevoked(
        observation_id=copy.id,
        user_id=copy.user_id,
        species_id=species_id,
        reason="duplicate",
        original_observation_id=original.id,
        revoked_at=now,
    )


def _reject_copy(
    copy: Observation, original: Observation, *, expert_id: uuid.UUID, geo: GeoSettings
) -> ObservationRejected:
    event = _apply_rejection(copy, RejectionReason.DUPLICATE, expert_id=expert_id, geo=geo)
    copy.duplicate_of_id = original.id
    return event


async def _copy_log(
    session: AsyncSession,
    copy: Observation,
    original: Observation,
    *,
    action: CopyAction,
    previous: ObservationStatus,
    species_id: uuid.UUID | None,
    expert_id: uuid.UUID,
) -> VerificationLog:
    attempt = max(copy.verification_attempts, 1)
    explanation = (
        "verification revoked: a later copy of an observation an expert approved"
        if action is CopyAction.REVOKED
        else "rejected: a later copy of an observation an expert approved"
    )
    return VerificationLog(
        observation_id=copy.id,
        attempt=attempt,
        seq=await _next_seq(session, copy.id, attempt),
        step=VerificationStep.EXPERT_DECISION,
        rule_name=DUPLICATE_REVOCATION_RULE,
        rule_version=DUPLICATE_REVOCATION_VERSION,
        outcome=StepOutcome.FAILED,
        score=None,
        weight=None,
        explanation=explanation,
        details={
            "action": DUPLICATE_REVOCATION_ACTION,
            "original_observation_id": str(original.id),
            "species_id": _str_or_none(species_id),
            "previous_status": previous.value,
        },
        duration_ms=None,
        actor_id=expert_id,
    )


async def settle_duplicate_copies(
    session: AsyncSession,
    original: Observation,
    *,
    expert_id: uuid.UUID,
    geo: GeoSettings,
    now: datetime,
    causation_id: uuid.UUID,
) -> tuple[SettledCopy, ...]:
    """Reject the later copies of ``original``, which ``expert_id`` just approved.

    See the module docstring (duplicate copies, locking). ``original`` must
    already be locked ``FOR UPDATE`` by the caller's transaction;
    ``causation_id`` is the event id of its decision. Adds the copies' log
    rows and events to the session (never flushes or commits) and returns
    what was done, in locking order.
    """
    latest = await latest_results_of(session, [original.id], (VerificationStep.DUPLICATE_CHECK,))
    copy_ids = conflicting_copy_ids(
        latest.get(original.id, {}).get(VerificationStep.DUPLICATE_CHECK)
    ) - {original.id}
    if not copy_ids:
        return ()
    copies = list(await session.scalars(later_copies_statement(original, copy_ids)))
    settled: list[SettledCopy] = []
    for copy in copies:
        if copy.deleted_at is not None:
            continue
        previous, species_id = copy.status, copy.species_id
        event: DomainEvent
        if previous is ObservationStatus.VERIFIED:
            action = CopyAction.REVOKED
            event = _revoke_copy(copy, original, expert_id=expert_id, geo=geo, now=now)
        elif previous is ObservationStatus.EXPERT_REVIEW:
            action = CopyAction.REJECTED
            event = _reject_copy(copy, original, expert_id=expert_id, geo=geo)
        else:
            continue
        session.add(
            await _copy_log(
                session,
                copy,
                original,
                action=action,
                previous=previous,
                species_id=species_id,
                expert_id=expert_id,
            )
        )
        event_id = record_event(session, event, causation_id=causation_id)
        settled.append(SettledCopy(copy.id, action, event_id))
    return tuple(settled)


async def decide(
    session: AsyncSession,
    scope: ReviewScope,
    observation_id: uuid.UUID,
    data: DecisionInput,
    *,
    geo: GeoSettings,
    now: datetime,
) -> DecisionOutcome:
    """Apply an expert decision (module docstring); flushes, never commits.

    An approval also settles the observation's conflicting later copies
    (:func:`settle_duplicate_copies`, listed in the outcome's ``copies``).

    Raises :class:`ObservationNotFoundError` (404), :class:`OwnObservationError`
    (403), :class:`NotReviewableError` / :class:`StaleVersionError` (409),
    :class:`SpeciesRequiredError`, :class:`DecisionSpeciesError`,
    :class:`SpeciesOutsideSpecialtyError` or
    :class:`RejectionReasonRequiredError` (422).
    """
    await get_reviewable(session, scope, observation_id)
    observation = await _lock_for_decision(session, observation_id)
    if observation is None:
        raise ObservationNotFoundError
    if observation.status is not ObservationStatus.EXPERT_REVIEW:
        raise NotReviewableError
    if observation.version_id != data.version_id:
        raise StaleVersionError
    if observation.deleted_at is not None:
        raise ObservationNotFoundError

    species: species_service.SpeciesBrief | None = None
    event: DomainEvent
    if data.action is ReviewAction.REJECT:
        if data.rejection_reason is None:
            raise RejectionReasonRequiredError
        event = _apply_rejection(
            observation, data.rejection_reason, expert_id=scope.user_id, geo=geo
        )
    else:
        species = await _decided_species(session, scope, observation, data)
        event = _apply_verification(observation, species, expert_id=scope.user_id, geo=geo, now=now)

    attempt = max(observation.verification_attempts, 1)
    session.add(
        VerificationLog(
            observation_id=observation.id,
            attempt=attempt,
            seq=await _next_seq(session, observation.id, attempt),
            step=VerificationStep.EXPERT_DECISION,
            rule_name=EXPERT_DECISION_RULE,
            rule_version=EXPERT_DECISION_VERSION,
            outcome=(
                StepOutcome.FAILED if data.action is ReviewAction.REJECT else StepOutcome.PASSED
            ),
            score=None,
            weight=None,
            explanation=_explanation(data),
            details={
                "action": data.action.value,
                "status": observation.status.value,
                "species_id": _str_or_none(species.id if species is not None else None),
                "predicted_species_id": _str_or_none(observation.predicted_species_id),
                "suggested_species_id": _str_or_none(observation.user_suggested_species_id),
                "rejection_reason": (
                    observation.rejection_reason.value
                    if observation.rejection_reason is not None
                    else None
                ),
                "comment": _stored_comment(data.comment),
                "is_location_sensitive": observation.is_location_sensitive,
                "location_visibility": observation.location_visibility.value,
                "grid_resolution": observation.grid_resolution,
            },
            duration_ms=None,
            actor_id=scope.user_id,
        )
    )
    event_id = record_event(session, event)
    copies: tuple[SettledCopy, ...] = ()
    if data.action is not ReviewAction.REJECT:
        copies = await settle_duplicate_copies(
            session, observation, expert_id=scope.user_id, geo=geo, now=now, causation_id=event_id
        )
    try:
        await session.flush()
    except StaleDataError:
        # The UPDATE matched no row of the version read under the lock.
        raise StaleVersionError from None
    return DecisionOutcome(observation, species, event_id, copies)
