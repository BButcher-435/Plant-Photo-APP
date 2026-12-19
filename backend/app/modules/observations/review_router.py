"""Expert review API (``/api/v1/review``, permission ``observation:review``).

Three calls decide an observation (FOG-7): queue -> open -> decide.

* ``GET /review/queue?category=&limit=&cursor=`` - observations waiting for
  an expert in the caller's scope, oldest first (``created_at, id``), the
  caller's own observations excluded; keyset cursor. Each item carries the
  review reasons and the rounded distance between the photo's EXIF GPS
  position and the submitted point (the ``location_consistency`` rule; never
  a coordinate).
* ``GET /review/observations/{id}`` - the decision screen: the EXIF-free
  display image (presigned while private), the predictions, the habitat and
  external reference results, the location region, ``observed_at``, the
  verification trail ordered by ``(attempt, seq)`` with sanitised details,
  the three most similar images with their observations, the suggested
  species and the ``version_id`` to decide with.
* ``POST /review/observations/{id}/decision`` - ``approve``,
  ``correct_and_approve`` or ``reject``. An approval also rejects the
  observation's conflicting later copies as duplicates in the same
  transaction (verified ones are revoked; listed in ``duplicate_copies``).
  After the commit a relay kick is scheduled and the photo's derivatives
  move to the bucket the new state calls for (public for a verified public
  observation, private otherwise), then those of every settled copy (back
  to private); a failed move is logged and repaired by the reconcile task.

Scope, location and decision rules: :mod:`app.modules.observations.review_service`.
Outside the scope: 404 ``observation_not_found``; the caller's own
observation: 403 ``own_observation``; decided meanwhile: 409
``not_reviewable``; changed meanwhile: 409 ``stale_version``.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Annotated

import structlog
from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db, get_db_session
from app.core.pagination import CursorCodecDep, CursorPage, PageRequestDep
from app.core.security import Permission
from app.events.publisher import schedule_relay
from app.modules.auth.dependencies import Principal, require_permission
from app.modules.media import service as media_service
from app.modules.observations import review_service as service
from app.modules.observations.enums import VerificationStep
from app.modules.observations.models import Observation, VerificationLog
from app.modules.observations.review_schemas import (
    CATEGORY_FILTER_MAX_LENGTH,
    ApproveDecision,
    CorrectAndApproveDecision,
    RejectDecision,
    ReviewDecisionOut,
    ReviewDecisionRequest,
    ReviewDetailOut,
    ReviewDuplicateCopyOut,
    ReviewLocationOut,
    ReviewPointOut,
    ReviewPredictionOut,
    ReviewQueueItem,
    ReviewRegionOut,
    ReviewTrailEntryOut,
)
from app.modules.observations.schemas import (
    H3CellOut,
    ObservationLocationOut,
    ObservationSpeciesOut,
)
from app.modules.observations.verification.builtin_rules import (
    HABITAT_MATCH_RULE,
    LOCATION_CONSISTENCY_RULE,
)
from app.modules.observations.verification.pipeline import sync_media_visibility
from app.modules.species import service as species_service

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/review", tags=["review"])

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
ReviewerDep = Annotated[Principal, Depends(require_permission(Permission.OBSERVATION_REVIEW))]
SpeciesBriefs = Mapping[uuid.UUID, species_service.SpeciesBrief]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


# --- Presentation ---------------------------------------------------------------


def _species_out(
    briefs: SpeciesBriefs, species_id: uuid.UUID | None
) -> ObservationSpeciesOut | None:
    brief = briefs.get(species_id) if species_id is not None else None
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


async def _variant_url(brief: media_service.MediaBrief | None, name: str) -> str | None:
    return None if brief is None else await media_service.variant_url(brief, name)


def _queue_fields(
    observation: Observation,
    *,
    results: Mapping[VerificationStep, VerificationLog],
    location_check: VerificationLog | None,
    species: SpeciesBriefs,
    thumb_url: str | None,
) -> dict[str, object]:
    return {
        "observation_id": observation.id,
        "created_at": observation.created_at,
        "category_code": observation.category_code,
        "thumb_url": thumb_url,
        "predicted_species": _species_out(species, observation.predicted_species_id),
        "predicted_confidence": service.predicted_confidence(
            observation, results.get(VerificationStep.VISUAL_RECOGNITION)
        ),
        "suggested_species": _species_out(species, observation.user_suggested_species_id),
        "confidence_score": observation.confidence_score,
        "reasons": service.review_reasons(results.get(VerificationStep.AGGREGATE)),
        "exif_distance_km": service.exif_distance_of(location_check),
        "is_location_sensitive": observation.is_location_sensitive,
    }


def _location_out(observation: Observation) -> ReviewLocationOut:
    location = service.expert_location(observation)
    if isinstance(location, service.ExpertRegion):
        return ReviewLocationOut(
            region=ReviewRegionOut(
                h3=location.cell,
                resolution=location.resolution,
                center=ReviewPointOut(latitude=location.latitude, longitude=location.longitude),
            ),
            public=None,
        )
    cell = (
        H3CellOut(h3=location.cell, resolution=location.cell_resolution)
        if location.cell is not None and location.cell_resolution is not None
        else None
    )
    return ReviewLocationOut(
        region=None,
        public=ObservationLocationOut(
            visibility=location.visibility,
            latitude=location.latitude,
            longitude=location.longitude,
            public_altitude_m=location.public_altitude_m,
            cell=cell,
        ),
    )


def _trail_out(trail: Sequence[VerificationLog]) -> list[ReviewTrailEntryOut]:
    return [
        ReviewTrailEntryOut(
            attempt=log.attempt,
            seq=log.seq,
            step=log.step,
            rule_name=log.rule_name,
            rule_version=log.rule_version,
            outcome=log.outcome,
            score=log.score,
            weight=log.weight,
            explanation=service.sanitize_text(log.explanation),
            details=service.sanitize_details(log.details),
            duration_ms=log.duration_ms,
            created_at=log.created_at,
        )
        for log in trail
    ]


def _prediction_out(
    prediction: service.PredictionView, species: SpeciesBriefs
) -> ReviewPredictionOut:
    brief = species.get(prediction.species_id) if prediction.species_id is not None else None
    return ReviewPredictionOut(
        species=_species_out(species, prediction.species_id),
        scientific_name=prediction.scientific_name
        or (brief.scientific_name if brief is not None else None),
        confidence=prediction.confidence,
    )


def _decision_input(
    body: ApproveDecision | CorrectAndApproveDecision | RejectDecision,
) -> service.DecisionInput:
    return service.DecisionInput(
        action=body.action,
        version_id=body.version_id,
        species_id=body.species_id if isinstance(body, CorrectAndApproveDecision) else None,
        rejection_reason=body.rejection_reason if isinstance(body, RejectDecision) else None,
        comment=body.comment,
    )


def _decision_out(outcome: service.DecisionOutcome) -> ReviewDecisionOut:
    observation = outcome.observation
    species = {outcome.species.id: outcome.species} if outcome.species is not None else {}
    return ReviewDecisionOut(
        observation_id=observation.id,
        status=observation.status,
        species=_species_out(species, observation.species_id),
        rejection_reason=observation.rejection_reason,
        verification_method=observation.verification_method,
        verified_at=observation.verified_at,
        is_location_sensitive=observation.is_location_sensitive,
        version_id=observation.version_id,
        duplicate_copies=[
            ReviewDuplicateCopyOut(observation_id=copy.observation_id, action=copy.action)
            for copy in outcome.copies
        ],
    )


async def _sync_photo(observation_id: uuid.UUID) -> None:
    """Move one decided observation's photo derivatives; a failure is only logged."""
    try:
        await sync_media_visibility(db.sessionmaker, observation_id)
    except Exception as exc:
        # The decision is committed; the reconcile task repairs the photo's bucket.
        logger.warning(
            "review_media_visibility_failed",
            observation_id=str(observation_id),
            error_type=type(exc).__name__,
        )


# --- Routes ---------------------------------------------------------------------


@router.get("/queue", response_model=CursorPage[ReviewQueueItem])
async def review_queue(
    principal: ReviewerDep,
    session: SessionDep,
    codec: CursorCodecDep,
    page: PageRequestDep,
    category: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=CATEGORY_FILTER_MAX_LENGTH,
            description="Only observations of this category",
        ),
    ] = None,
) -> CursorPage[ReviewQueueItem]:
    """Observations waiting for the caller's decision, oldest first."""
    scope = await service.load_scope(session, principal.user_id)
    observations, next_cursor = await service.list_queue(
        session, scope, category=category, limit=page.limit, codec=codec, cursor=page.cursor
    )
    observation_ids = [observation.id for observation in observations]
    results = await service.latest_results_of(session, observation_ids, service.QUEUE_SUMMARY_STEPS)
    location_checks = await service.latest_rule_results_of(
        session, observation_ids, LOCATION_CONSISTENCY_RULE
    )
    species = await species_service.get_species_briefs(
        session,
        {
            species_id
            for observation in observations
            for species_id in (
                observation.predicted_species_id,
                observation.user_suggested_species_id,
            )
            if species_id is not None
        },
    )
    media = await media_service.get_media_briefs(
        session, [observation.media_id for observation in observations]
    )
    items = [
        ReviewQueueItem.model_validate(
            _queue_fields(
                observation,
                results=results.get(observation.id, {}),
                location_check=location_checks.get(observation.id),
                species=species,
                thumb_url=await _variant_url(
                    media.get(observation.media_id), media_service.THUMBNAIL_VARIANT
                ),
            )
        )
        for observation in observations
    ]
    return CursorPage[ReviewQueueItem](items=items, next_cursor=next_cursor)


@router.get("/observations/{observation_id}", response_model=ReviewDetailOut)
async def review_detail(
    observation_id: uuid.UUID, principal: ReviewerDep, session: SessionDep
) -> ReviewDetailOut:
    """Everything needed to decide on one observation (404 outside the caller's scope)."""
    scope = await service.load_scope(session, principal.user_id)
    observation = await service.get_reviewable(session, scope, observation_id)
    trail = await service.load_trail(session, observation.id)
    results = service.latest_results(trail)
    predictions = service.predictions_of(results.get(VerificationStep.VISUAL_RECOGNITION))
    species = await species_service.get_species_briefs(
        session,
        {
            species_id
            for species_id in (
                observation.predicted_species_id,
                observation.user_suggested_species_id,
                *(prediction.species_id for prediction in predictions),
            )
            if species_id is not None
        },
    )
    media = await media_service.get_media_brief(session, observation.media_id)
    similar = await service.similar_observations(session, observation.media_id)
    return ReviewDetailOut.model_validate(
        {
            **_queue_fields(
                observation,
                results=results,
                location_check=service.latest_rule_result(trail, LOCATION_CONSISTENCY_RULE),
                species=species,
                thumb_url=await _variant_url(media, media_service.THUMBNAIL_VARIANT),
            ),
            "status": observation.status,
            "observed_at": observation.observed_at,
            "version_id": observation.version_id,
            "display_url": await _variant_url(media, media_service.DISPLAY_VARIANT),
            "predictions": [_prediction_out(prediction, species) for prediction in predictions],
            # The view dataclasses carry exactly the response fields.
            "habitat": service.habitat_of(service.latest_rule_result(trail, HABITAT_MATCH_RULE)),
            "external_reference": service.external_reference_of(
                results.get(VerificationStep.EXTERNAL_REFERENCE)
            ),
            "location": _location_out(observation),
            "trail": _trail_out(trail),
            "similar": similar,
        }
    )


@router.post("/observations/{observation_id}/decision", response_model=ReviewDecisionOut)
async def decide_observation(
    observation_id: uuid.UUID,
    body: Annotated[ReviewDecisionRequest, Body()],
    *,
    principal: ReviewerDep,
    session: SessionDep,
    request: Request,
    background_tasks: BackgroundTasks,
) -> ReviewDecisionOut:
    """Approve, correct and approve, or reject an observation in the caller's scope."""
    settings = _settings(request)
    scope = await service.load_scope(session, principal.user_id)
    outcome = await service.decide(
        session,
        scope,
        observation_id,
        _decision_input(body),
        geo=settings.geo,
        now=datetime.now(UTC),
    )
    observation = outcome.observation
    await session.commit()
    logger.info(
        "observation_reviewed",
        observation_id=str(observation.id),
        expert_id=str(principal.user_id),
        action=body.action.value,
        status=observation.status.value,
        location_visibility=observation.location_visibility.value,
        is_location_sensitive=observation.is_location_sensitive,
        duplicate_copies=len(outcome.copies),
    )
    for copy in outcome.copies:
        logger.info(
            "duplicate_copy_settled",
            observation_id=str(copy.observation_id),
            original_observation_id=str(observation.id),
            expert_id=str(principal.user_id),
            action=copy.action.value,
        )
    schedule_relay(background_tasks, settings)
    # The decided observation first, then every settled copy (back to private).
    await _sync_photo(observation.id)
    for copy in outcome.copies:
        await _sync_photo(copy.observation_id)
    return _decision_out(outcome)
