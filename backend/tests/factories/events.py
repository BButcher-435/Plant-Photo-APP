"""Domain events for consumer tests, delivered the way the outbox relay delivers them.

``envelope`` wraps any domain event exactly like the relay does with an
outbox row (:func:`app.events.publisher.build_envelope`): a UUIDv7 event id
(as :func:`app.events.outbox.record_event` assigns), the tracing headers
``record_event`` stores (``correlation_id``, ``causation_id``) and the
payload in JSON mode, so a consumer test calls
``await handle(envelope(event), deps=...)`` without an outbox row.

``verified_event``/``deleted_event``/``revoked_event`` describe a stored
observation (:func:`tests.factories.observations.create_observation`).
:class:`RecordingKick` stands in for the relay kick
(:func:`app.events.publisher.request_relay_sync`) of the handlers that record
events.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings
from app.core.orm import uuid7
from app.events.events import (
    DomainEvent,
    EventEnvelope,
    ObservationDeleted,
    ObservationVerificationRevoked,
    ObservationVerified,
)
from app.events.outbox import event_headers
from app.modules.observations.models import Observation


def envelope(
    event: DomainEvent,
    *,
    event_id: uuid.UUID | None = None,
    correlation_id: str | None = None,
    causation_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """The JSON-safe envelope of ``event`` as the relay sends it."""
    return EventEnvelope(
        event_id=event_id or uuid7(),
        event_type=event.event_type,
        event_version=event.event_version,
        aggregate_type=event.aggregate_type,
        aggregate_id=event.aggregate_id(),
        payload=event.model_dump(mode="json"),
        headers=event_headers(correlation_id=correlation_id, causation_id=causation_id),
        occurred_at=datetime.now(UTC),
    ).model_dump(mode="json")


def verified_event(observation: Observation) -> ObservationVerified:
    """The ``observation.verified`` event of a verified observation."""
    assert observation.species_id is not None
    return ObservationVerified(
        observation_id=observation.id,
        user_id=observation.user_id,
        species_id=observation.species_id,
        category_code=observation.category_code,
        verification_method="automatic",
        confidence_score=observation.confidence_score,
        is_location_sensitive=observation.is_location_sensitive,
        observed_at=observation.observed_at,
        verified_at=observation.verified_at or datetime.now(UTC),
    )


def deleted_event(observation: Observation, *, was_verified: bool = True) -> ObservationDeleted:
    """The ``observation.deleted`` event of an observation."""
    return ObservationDeleted(
        observation_id=observation.id, user_id=observation.user_id, was_verified=was_verified
    )


def revoked_event(
    observation: Observation, *, original_observation_id: uuid.UUID | None = None
) -> ObservationVerificationRevoked:
    """The ``observation.verification_revoked`` event of a (later duplicate) observation."""
    assert observation.species_id is not None
    return ObservationVerificationRevoked(
        observation_id=observation.id,
        user_id=observation.user_id,
        species_id=observation.species_id,
        reason="duplicate",
        original_observation_id=original_observation_id or uuid7(),
        revoked_at=datetime.now(UTC),
    )


class RecordingKick:
    """Records relay kicks; ``error`` makes every kick raise it."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[Settings] = []
        self.error = error

    def __call__(self, settings: Settings) -> bool:
        self.calls.append(settings)
        if self.error is not None:
            raise self.error
        return True
