"""Test data of the duplicate revocation tests: an original in review and its later copies.

``create_original`` stores an ``expert_review`` observation the way the
pipeline leaves an earlier photo whose later copy had already been accepted:
its trail (built-in details formats, :mod:`tests.factories.review`) ends with
a ``duplicate_check`` row listing ``matches`` and an aggregate row with the
review ``reasons`` (``duplicate_conflict`` by default). ``conflict_match``
and ``ignored_match`` build the match entries exactly as
:class:`app.modules.observations.verification.builtin_rules.DuplicateCheckRule`
writes them. ``create_verified_copy`` stores a verified later copy.

Every row gets an explicit ``created_at`` (:func:`at`) so that "later" in
``(created_at, id)`` never depends on which test transaction committed first.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility, LocationVisibility
from app.core.storage import Bucket
from app.events.models import OutboxEvent
from app.modules.observations.enums import ObservationStatus, StepOutcome, VerificationStep
from app.modules.observations.models import Observation, VerificationLog
from tests.factories.observations import create_observation
from tests.factories.review import (
    TrailPrediction,
    create_review_observation,
    retry_trail,
    review_trail,
)
from tests.integration.observations.helpers import load_media

# Base time of the arranged rows: the original at minute 0, its copies later.
BASE_CREATED_AT: Final = datetime(2026, 4, 12, 10, 0, tzinfo=UTC)
CONFLICT_EXPLANATION: Final = (
    "a later observation with a copy of the photo was already accepted; "
    "experts decide which one is the original"
)


def at(minutes: int) -> datetime:
    """``BASE_CREATED_AT`` plus ``minutes``."""
    return BASE_CREATED_AT + timedelta(minutes=minutes)


def _match(observation: Observation, status: str) -> dict[str, Any]:
    return {
        "media_id": str(observation.media_id),
        "kind": "exact",
        "purpose": "observation",
        "phash_distance": 0,
        "dhash_distance": 0,
        "similarity": 1.0,
        "observation_id": str(observation.id),
        "observation_status": status,
        "counted": False,
        "conflict": False,
        "ignored_reason": None,
    }


def conflict_match(observation: Observation, *, status: str | None = None) -> dict[str, Any]:
    """A later copy that had passed its own duplicate check (``conflict: true``)."""
    match = _match(observation, status or observation.status.value)
    match["conflict"] = True
    return match


def ignored_match(
    observation: Observation, reason: str, *, status: str | None = None
) -> dict[str, Any]:
    """A match the duplicate check ignored (``later``, ``deleted``, ...)."""
    match = _match(observation, status or observation.status.value)
    match["ignored_reason"] = reason
    return match


async def create_original(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    matches: Sequence[dict[str, Any]],
    predicted_species_id: uuid.UUID | None,
    media_id: uuid.UUID | None = None,
    reasons: Sequence[str] = ("duplicate_conflict",),
    attempts: int = 1,
    created_at: datetime = BASE_CREATED_AT,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
) -> Observation:
    """An ``expert_review`` observation whose latest duplicate check found ``matches``."""
    observation = await create_review_observation(
        session,
        user_id=user_id,
        media_id=media_id,
        predicted_species_id=predicted_species_id,
        reasons=reasons,
        attempts=attempts,
        created_at=created_at,
        visibility=visibility,
        with_trail=False,
    )
    for attempt in range(1, attempts):
        session.add_all(retry_trail(observation.id, attempt))
    rows = review_trail(
        observation.id,
        max(attempts, 1),
        predictions=[TrailPrediction(predicted_species_id, 0.62)] if predicted_species_id else [],
        predicted_species_id=predicted_species_id,
        habitat=None,
        external=None,
        reasons=reasons,
        confidence_score=0.42,
    )
    duplicate = next(row for row in rows if row.step is VerificationStep.DUPLICATE_CHECK)
    conflicts = any(match.get("conflict") is True for match in matches)
    duplicate.outcome = StepOutcome.INCONCLUSIVE if conflicts else StepOutcome.PASSED
    duplicate.explanation = (
        CONFLICT_EXPLANATION
        if conflicts
        else "only rejected, deleted or unattached copies were found"
    )
    duplicate.details = {"matches": [dict(match) for match in matches], "duplicate_of_id": None}
    session.add_all(rows)
    await session.commit()
    return observation


async def create_verified_copy(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    species_id: uuid.UUID,
    created_at: datetime,
    media_id: uuid.UUID | None = None,
    requested: LocationVisibility = LocationVisibility.EXACT,
    is_location_sensitive: bool = False,
    deleted: bool = False,
) -> Observation:
    """A verified (automatically) later copy; exact location unless sensitive."""
    return await create_observation(
        session,
        user_id=user_id,
        media_id=media_id,
        status=ObservationStatus.VERIFIED,
        species_id=species_id,
        category_code="flower",
        requested=requested,
        is_location_sensitive=is_location_sensitive,
        created_at=created_at,
        deleted=deleted,
    )


async def buckets(session: AsyncSession, media_id: uuid.UUID) -> set[str]:
    """The buckets holding the media's derivatives."""
    asset = await load_media(session, media_id)
    return {location["bucket"] for location in asset.variants.values()}


PUBLIC_BUCKET: Final = {Bucket.PUBLIC.value}
PRIVATE_BUCKET: Final = {Bucket.ORIGINALS.value}


async def events_of(session: AsyncSession, observation_id: uuid.UUID) -> list[OutboxEvent]:
    """The outbox rows of one observation, in the order they were recorded."""
    rows = list(
        (
            await session.scalars(
                sa.select(OutboxEvent)
                .where(
                    OutboxEvent.aggregate_type == "observation",
                    OutboxEvent.aggregate_id == str(observation_id),
                )
                .order_by(OutboxEvent.id)
                .execution_options(populate_existing=True)
            )
        ).all()
    )
    await session.commit()
    return rows


async def logs_of(session: AsyncSession, observation_id: uuid.UUID) -> list[VerificationLog]:
    """The observation's ``verification_logs`` rows ordered by ``(attempt, seq)``."""
    rows = list(
        (
            await session.scalars(
                sa.select(VerificationLog)
                .where(VerificationLog.observation_id == observation_id)
                .order_by(VerificationLog.attempt, VerificationLog.seq)
                .execution_options(populate_existing=True)
            )
        ).all()
    )
    await session.commit()
    return rows
