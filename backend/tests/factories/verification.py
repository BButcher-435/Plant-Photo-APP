"""Verification test data: submitted observations, their envelopes, adapter doubles.

``create_submission`` stores what the observation API stores for a new
observation, in one transaction: an ``uploaded`` photo (real bytes in the
``ingested/`` key space, so the pipeline processes them), the ``pending``
observation (plain insert; the location is generalised with the real
:func:`app.modules.observations.geo.generalize_location`, so every row meets
the location CHECK constraints) and its ``observation.submitted`` outbox row.
It returns a :class:`Submission` holding the envelope the relay would send
(:func:`app.events.publisher.build_envelope`). Storing the photo needs the
process-wide ``object_storage`` (the ``worker_resources`` fixture).

Test points (:data:`SPIL_POINT`, :data:`NEAR_POINT`, :data:`ANKARA_POINT`)
satisfy :func:`tests.privacy.check_test_point` and lie more than 0.002
degrees from their res-7 cell centre in both axes, so no generalised
location resembles the raw point. ``SPIL_POINT`` is inside the Manisa range
of ``tests.factories.species.MANISA_HABITAT_WKT``, ``NEAR_POINT`` about
19 km north of it, ``ANKARA_POINT`` about 450 km away.

The adapter doubles (:class:`ScriptedClassifier`,
:class:`ScriptedExternalReference`, :class:`ScriptedStage`) play back a
script of answers and exceptions, e.g. a classifier that is unavailable on
the first attempt and answers on the second (FOG-4).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.core.config import Settings, get_settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.orm import uuid7
from app.events.events import ObservationSubmitted
from app.events.models import OutboxEvent, ProcessedEvent
from app.events.outbox import record_event
from app.events.publisher import build_envelope
from app.modules.media.enums import MediaPurpose
from app.modules.observations.enums import LocationSource, ObservationStatus
from app.modules.observations.geo import generalize_location, point_wkb
from app.modules.observations.models import Observation, VerificationLog
from app.modules.observations.verification.external import ExternalReferenceResult
from app.modules.observations.verification.moderation import StageVerdict
from app.modules.observations.verification.rules import MediaFacts, Prediction
from app.modules.species.service import SpeciesBrief
from tests.factories.media import create_uploaded_media, image_bytes


@dataclass(frozen=True, slots=True)
class TestPoint:
    """A raw GPS position used by the tests (latitude, longitude, altitude in metres)."""

    __test__ = False  # not a pytest test class

    latitude: float
    longitude: float
    altitude_m: float | None


SPIL_POINT: Final = TestPoint(38.5777116, 27.466547, 1043.7)
NEAR_POINT: Final = TestPoint(38.974054, 27.4867924, 512.3)
ANKARA_POINT: Final = TestPoint(39.9007869, 32.8430038, 938.1)
# April: inside the Anemone coronaria test species' active months (2..5).
APRIL_OBSERVED_AT: Final = datetime(2026, 4, 12, 9, 30, tzinfo=UTC)
JULY_OBSERVED_AT: Final = datetime(2026, 7, 12, 9, 30, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Submission:
    """A stored ``pending`` observation and the envelope of its submitted event."""

    observation_id: uuid.UUID
    user_id: uuid.UUID
    media_id: uuid.UUID
    event_id: uuid.UUID
    envelope: dict[str, Any]
    point: TestPoint = field(repr=False)


async def create_submission(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    media_id: uuid.UUID | None = None,
    seed: int = 0,
    data: bytes | None = None,
    content_type: str = "image/jpeg",
    point: TestPoint = SPIL_POINT,
    requested: LocationVisibility = LocationVisibility.EXACT,
    suggested: SpeciesBrief | None = None,
    category_code: str | None = "flower",
    observed_at: datetime = APRIL_OBSERVED_AT,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    created_at: datetime | None = None,
    settings: Settings | None = None,
) -> Submission:
    """Store a submitted observation like the API does (see the module docstring).

    The photo is ``data`` (default ``image_bytes(seed)``), stored as a new
    upload, unless ``media_id`` names an existing asset (then nothing is
    stored). The sensitivity snapshot follows the suggested species, else
    fails closed (True).
    """
    geo = (settings or get_settings()).geo
    if media_id is None:
        media_id = await create_uploaded_media(
            session,
            owner_id=user_id,
            purpose=MediaPurpose.OBSERVATION,
            data=image_bytes(seed) if data is None else data,
            content_type=content_type,
            commit=False,
        )
    sensitive = suggested.is_location_sensitive if suggested is not None else True
    location = generalize_location(
        latitude=point.latitude,
        longitude=point.longitude,
        altitude_m=point.altitude_m,
        requested=requested,
        is_sensitive=sensitive,
        geo=geo,
    )
    public = (
        None
        if location.public_latitude is None or location.public_longitude is None
        else point_wkb(location.public_latitude, location.public_longitude)
    )
    observation = Observation(
        id=uuid7(),
        user_id=user_id,
        media_id=media_id,
        category_code=category_code,
        user_suggested_species_id=suggested.id if suggested is not None else None,
        status=ObservationStatus.PENDING,
        raw_location=point_wkb(point.latitude, point.longitude),
        altitude_m=point.altitude_m,
        location_source=LocationSource.DEVICE_GPS,
        is_location_sensitive=sensitive,
        requested_location_visibility=requested,
        location_visibility=location.location_visibility,
        generalized_grid_id=location.grid_id,
        grid_resolution=location.grid_resolution,
        public_location=public,
        public_altitude_m=location.public_altitude_m,
        observed_at=observed_at,
        visibility=visibility,
    )
    if created_at is not None:
        observation.created_at = created_at
    session.add(observation)
    await session.flush()
    event_id = record_event(
        session,
        ObservationSubmitted(observation_id=observation.id, user_id=user_id, media_id=media_id),
    )
    await session.commit()
    row = await session.scalar(
        sa.select(OutboxEvent)
        .where(OutboxEvent.id == event_id)
        .execution_options(populate_existing=True)
    )
    assert row is not None
    envelope = build_envelope(row)
    await session.commit()
    return Submission(observation.id, user_id, media_id, event_id, envelope, point)


# --- Reading the results ---------------------------------------------------------------------


async def load_observation(session: AsyncSession, observation_id: uuid.UUID) -> Observation:
    """The committed observation (raw columns included), refreshed from the database."""
    await session.commit()
    observation = await session.scalar(
        sa.select(Observation)
        .where(Observation.id == observation_id)
        .options(undefer(Observation.raw_location), undefer(Observation.altitude_m))
        .execution_options(populate_existing=True)
    )
    assert observation is not None
    # Ends the read transaction without expiring the loaded instance.
    await session.commit()
    return observation


async def verification_logs(
    session: AsyncSession, observation_id: uuid.UUID
) -> list[VerificationLog]:
    """The observation's verification trail in ``(attempt, seq)`` order."""
    await session.commit()
    rows = list(
        await session.scalars(
            sa.select(VerificationLog)
            .where(VerificationLog.observation_id == observation_id)
            .order_by(VerificationLog.attempt, VerificationLog.seq)
            .execution_options(populate_existing=True)
        )
    )
    await session.commit()
    return rows


async def outbox_events(
    session: AsyncSession, observation_id: uuid.UUID, *, event_type: str | None = None
) -> list[OutboxEvent]:
    """The observation's outbox rows in recording order (optionally of one type)."""
    await session.commit()
    query = (
        sa.select(OutboxEvent)
        .where(
            OutboxEvent.aggregate_type == "observation",
            OutboxEvent.aggregate_id == str(observation_id),
        )
        .order_by(OutboxEvent.occurred_at, OutboxEvent.id)
        .execution_options(populate_existing=True)
    )
    if event_type is not None:
        query = query.where(OutboxEvent.event_type == event_type)
    rows = list(await session.scalars(query))
    await session.commit()
    return rows


async def is_processed(session: AsyncSession, event_id: uuid.UUID, consumer: str) -> bool:
    """Whether ``consumer`` recorded ``event_id`` in ``processed_events``."""
    await session.commit()
    found = await session.scalar(
        sa.select(sa.func.count())
        .select_from(ProcessedEvent)
        .where(ProcessedEvent.event_id == event_id, ProcessedEvent.consumer == consumer)
    )
    await session.commit()
    return bool(found)


async def set_observation(session: AsyncSession, observation_id: uuid.UUID, **values: Any) -> None:
    """Change observation columns directly (simulating other actors), committed."""
    await session.commit()
    await session.execute(
        sa.update(Observation)
        .where(Observation.id == observation_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    await session.commit()


# --- Adapter doubles -------------------------------------------------------------------------

Answer = Any  # a value to return, or an exception (instance) to raise


class _Script:
    """Plays back answers; the last one repeats once the script is exhausted."""

    def __init__(self, answers: Sequence[Answer]) -> None:
        if not answers:
            msg = "a script needs at least one answer"
            raise ValueError(msg)
        self._answers = list(answers)
        self.calls = 0

    def next(self) -> Answer:
        index = min(self.calls, len(self._answers) - 1)
        self.calls += 1
        answer = self._answers[index]
        if isinstance(answer, BaseException):
            raise answer
        return answer


class ScriptedClassifier:
    """A classifier answering from a script of prediction lists and exceptions."""

    name = "scripted"
    version = "1"

    def __init__(self, *answers: list[Prediction] | BaseException) -> None:
        self._script = _Script(answers)
        self.requests: list[dict[str, Any]] = []

    @property
    def calls(self) -> int:
        return self._script.calls

    async def predict(
        self,
        media: MediaFacts,
        *,
        category_code: str | None,
        suggested_species_id: uuid.UUID | None,
        top_k: int,
    ) -> list[Prediction]:
        self.requests.append(
            {
                "media_id": media.media_id,
                "category_code": category_code,
                "suggested_species_id": suggested_species_id,
                "top_k": top_k,
            }
        )
        predictions: list[Prediction] = self._script.next()
        return predictions


class ScriptedExternalReference:
    """An external reference answering from a script of results and exceptions."""

    name = "scripted_reference"
    version = "1"

    def __init__(self, *answers: ExternalReferenceResult | BaseException) -> None:
        self._script = _Script(answers)
        self.cells: list[int] = []

    @property
    def calls(self) -> int:
        return self._script.calls

    async def lookup(self, species: SpeciesBrief, *, cell: int) -> ExternalReferenceResult:
        self.cells.append(cell)
        result: ExternalReferenceResult = self._script.next()
        return result


class ScriptedStage:
    """A moderation stage answering from a script of verdicts and exceptions."""

    version = "1"

    def __init__(self, name: str, *answers: StageVerdict | BaseException) -> None:
        self.name = name
        self._script = _Script(answers)

    @property
    def calls(self) -> int:
        return self._script.calls

    async def check(self, media: MediaFacts) -> StageVerdict:
        verdict: StageVerdict = self._script.next()
        return verdict


def matched_reference(score: float = 1.0) -> ExternalReferenceResult:
    """A matched external reference result of ``score``."""
    return ExternalReferenceResult(
        matched=True, score=score, source=ScriptedExternalReference.name, details={}
    )
