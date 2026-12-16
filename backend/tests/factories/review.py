"""Expert review test data: experts and observations waiting in ``expert_review``.

``create_review_observation`` stores an observation the way the verification
pipeline leaves it in ``expert_review``: status, ``predicted_species_id``,
``confidence_score``, ``verification_attempts`` and a verification trail
whose rows use the built-in rules' ``details`` formats
(:mod:`app.modules.observations.verification.builtin_rules`). Earlier
attempts (``attempts > 1``) leave an ERROR row of the visual recognition
step and an ERROR aggregate (a retry), the last attempt one row per
built-in rule plus the ``aggregate`` row with the review ``reasons``. The
row is inserted directly (no pipeline run, no stored photo unless
``media_id`` names a processed one), with the location generalised by the
real :func:`app.modules.observations.geo.generalize_location`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings
from app.core.enums import ContentVisibility, LocationVisibility, UserRole
from app.modules.auth.models import User
from app.modules.observations.enums import ObservationStatus, StepOutcome, VerificationStep
from app.modules.observations.models import Observation, VerificationLog
from tests.factories.auth import create_user
from tests.factories.observations import (
    SPIL_ALTITUDE_M,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
    create_observation,
)

DEFAULT_REASONS: Final = ("low_confidence",)
AUTO_VERIFY_THRESHOLD: Final = 0.8
MIN_PREDICTION_CONFIDENCE: Final = 0.3


@dataclass(frozen=True, slots=True)
class TrailPrediction:
    """A classifier prediction to record in the visual recognition row."""

    species_id: uuid.UUID | None
    confidence: float
    scientific_name: str | None = None

    def to_details(self) -> dict[str, Any]:
        return {
            "species_id": None if self.species_id is None else str(self.species_id),
            "scientific_name": self.scientific_name,
            "confidence": round(self.confidence, 4),
        }


async def create_expert(
    session: AsyncSession,
    *,
    specialties: Iterable[str] = ("flower",),
    settings: SecuritySettings | None = None,
    **kwargs: Any,
) -> User:
    """An active user with the ``expert`` role and ``specialties``."""
    return await create_user(
        session, role=UserRole.EXPERT, specialties=specialties, settings=settings, **kwargs
    )


def _log(
    observation_id: uuid.UUID,
    attempt: int,
    seq: int,
    step: VerificationStep,
    outcome: StepOutcome,
    *,
    explanation: str,
    details: Mapping[str, Any],
    score: float | None = None,
    weight: float | None = None,
) -> VerificationLog:
    return VerificationLog(
        observation_id=observation_id,
        attempt=attempt,
        seq=seq,
        step=step,
        rule_name=step.value,
        rule_version="1",
        outcome=outcome,
        score=score,
        weight=weight,
        explanation=explanation,
        details=dict(details),
        duration_ms=3,
    )


def retry_trail(observation_id: uuid.UUID, attempt: int) -> list[VerificationLog]:
    """The rows of an attempt that ended in a retry (classifier unavailable)."""
    return [
        _log(
            observation_id,
            attempt,
            0,
            VerificationStep.CONTENT_MODERATION,
            StepOutcome.PASSED,
            explanation="all moderation stages passed",
            details={"passed": True, "failed_stage": None, "reason": None, "stages": []},
        ),
        _log(
            observation_id,
            attempt,
            1,
            VerificationStep.VISUAL_RECOGNITION,
            StepOutcome.ERROR,
            explanation="ClassifierUnavailableError: classifier unavailable",
            details={"error_type": "ClassifierUnavailableError", "on_error": "retry"},
        ),
        _log(
            observation_id,
            attempt,
            2,
            VerificationStep.AGGREGATE,
            StepOutcome.ERROR,
            explanation="a dependency is unavailable; retry scheduled",
            details={"decision": "retry", "status": "pending", "reasons": []},
        ),
    ]


def review_trail(
    observation_id: uuid.UUID,
    attempt: int,
    *,
    predictions: Sequence[TrailPrediction],
    predicted_species_id: uuid.UUID | None,
    habitat: Mapping[str, Any] | None,
    external: Mapping[str, Any] | None,
    reasons: Sequence[str],
    confidence_score: float | None,
) -> list[VerificationLog]:
    """The rows of an attempt that ended in ``expert_review`` (built-in details formats)."""
    top = predictions[0].confidence if predictions else 0.0
    rows = [
        _log(
            observation_id,
            attempt,
            0,
            VerificationStep.CONTENT_MODERATION,
            StepOutcome.PASSED,
            explanation="all moderation stages passed",
            details={"passed": True, "failed_stage": None, "reason": None, "stages": []},
        ),
        _log(
            observation_id,
            attempt,
            1,
            VerificationStep.DUPLICATE_CHECK,
            StepOutcome.PASSED,
            explanation="no duplicate found",
            details={"matches": [], "duplicate_of_id": None},
        ),
        _log(
            observation_id,
            attempt,
            2,
            VerificationStep.VISUAL_RECOGNITION,
            StepOutcome.INCONCLUSIVE,
            score=top,
            weight=0.5,
            explanation="the top prediction is below the minimum confidence",
            details={
                "classifier": "mock",
                "classifier_version": "1",
                "top_k": 5,
                "min_confidence": MIN_PREDICTION_CONFIDENCE,
                "predictions": [prediction.to_details() for prediction in predictions],
                "predicted_species_id": (
                    None if predicted_species_id is None else str(predicted_species_id)
                ),
                "decided_species_id": None,
            },
        ),
    ]
    if habitat is None:
        rows.append(
            _log(
                observation_id,
                attempt,
                3,
                VerificationStep.HABITAT_MATCH,
                StepOutcome.SKIPPED,
                explanation="no species was decided",
                details={"reason": "no_species"},
            )
        )
    else:
        rows.append(
            _log(
                observation_id,
                attempt,
                3,
                VerificationStep.HABITAT_MATCH,
                StepOutcome.INCONCLUSIVE,
                score=float(habitat.get("score", 0.4)),
                weight=0.3,
                explanation="the location is outside the range",
                details={key: value for key, value in habitat.items() if key != "score"},
            )
        )
    if external is None:
        rows.append(
            _log(
                observation_id,
                attempt,
                4,
                VerificationStep.EXTERNAL_REFERENCE,
                StepOutcome.SKIPPED,
                explanation="no species was decided",
                details={"reason": "no_species", "source": "mock"},
            )
        )
    else:
        rows.append(
            _log(
                observation_id,
                attempt,
                4,
                VerificationStep.EXTERNAL_REFERENCE,
                StepOutcome.PASSED,
                score=1.0,
                weight=0.2,
                explanation="mock confirms the species here",
                details=external,
            )
        )
    rows.append(
        _log(
            observation_id,
            attempt,
            5,
            VerificationStep.AGGREGATE,
            StepOutcome.INCONCLUSIVE,
            score=confidence_score,
            explanation="expert review: " + ", ".join(reasons),
            details={
                "decision": "expert_review",
                "status": "expert_review",
                "score": confidence_score,
                "threshold": AUTO_VERIFY_THRESHOLD,
                "reasons": list(reasons),
                "rejection_reason": None,
                "species_id": None,
                "predicted_species_id": (
                    None if predicted_species_id is None else str(predicted_species_id)
                ),
                "duplicate_of_id": None,
                "contributions": [],
                "errors": [],
                "is_location_sensitive": True,
                "location_visibility": "generalized",
                "grid_resolution": 6,
            },
        )
    )
    return rows


async def create_review_observation(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    media_id: uuid.UUID | None = None,
    category_code: str | None = "flower",
    suggested_species_id: uuid.UUID | None = None,
    predicted_species_id: uuid.UUID | None = None,
    predictions: Sequence[TrailPrediction] | None = None,
    confidence_score: float | None = 0.42,
    reasons: Sequence[str] = DEFAULT_REASONS,
    attempts: int = 1,
    habitat: Mapping[str, Any] | None = None,
    external: Mapping[str, Any] | None = None,
    latitude: float = SPIL_LATITUDE,
    longitude: float = SPIL_LONGITUDE,
    altitude_m: float | None = SPIL_ALTITUDE_M,
    requested: LocationVisibility = LocationVisibility.EXACT,
    is_location_sensitive: bool = True,
    species_id: uuid.UUID | None = None,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    created_at: datetime | None = None,
    deleted: bool = False,
    with_trail: bool = True,
) -> Observation:
    """An ``expert_review`` observation with its trail (see the module docstring), committed.

    ``predictions`` default to one prediction of ``predicted_species_id`` at
    confidence 0.62 (none without a predicted species).
    """
    observation = await create_observation(
        session,
        user_id=user_id,
        media_id=media_id,
        latitude=latitude,
        longitude=longitude,
        altitude_m=altitude_m,
        requested=requested,
        is_location_sensitive=is_location_sensitive,
        status=ObservationStatus.EXPERT_REVIEW,
        species_id=species_id,
        suggested_species_id=suggested_species_id,
        category_code=category_code,
        visibility=visibility,
        created_at=created_at,
        deleted=deleted,
        commit=False,
    )
    observation.predicted_species_id = predicted_species_id
    observation.confidence_score = confidence_score
    observation.verification_attempts = attempts
    if predictions is None:
        predictions = [TrailPrediction(predicted_species_id, 0.62)] if predicted_species_id else []
    if with_trail:
        for attempt in range(1, attempts):
            session.add_all(retry_trail(observation.id, attempt))
        session.add_all(
            review_trail(
                observation.id,
                max(attempts, 1),
                predictions=predictions,
                predicted_species_id=predicted_species_id,
                habitat=habitat,
                external=external,
                reasons=reasons,
                confidence_score=confidence_score,
            )
        )
    await session.flush()
    await session.commit()
    return observation
