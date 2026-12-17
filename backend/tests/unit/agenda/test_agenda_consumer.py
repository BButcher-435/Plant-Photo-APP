"""The ``agenda`` consumer and journal rules that need no database."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.events.consumer import PermanentEventError
from app.events.events import (
    ObservationDeleted,
    ObservationRejected,
    ObservationVerificationRevoked,
    ObservationVerified,
)
from app.modules.agenda import service
from app.modules.agenda.consumers import AgendaDeps, handle
from app.modules.observations.enums import ObservationStatus, VerificationMethod
from app.modules.observations.service import ProjectionFacts
from app.workers.runtime import RetryRequested
from tests.factories.events import envelope

NOW = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
USER_ID = uuid.UUID("0193b7c4-0000-7000-8000-000000000002")
OBSERVATION_ID = uuid.UUID("0193b7c4-0000-7000-8000-000000000004")
SPECIES_ID = uuid.UUID("0193b7c4-0000-7000-8000-000000000006")

FACTS = ProjectionFacts(
    observation_id=OBSERVATION_ID,
    user_id=USER_ID,
    status=ObservationStatus.VERIFIED,
    is_deleted=False,
    visibility=ContentVisibility.PUBLIC,
    location_visibility=LocationVisibility.HIDDEN,
    species_id=SPECIES_ID,
    category_code="flower",
    is_location_sensitive=True,
    observed_at=NOW,
    verified_at=NOW,
    verification_method=VerificationMethod.AUTOMATIC,
    confidence_score=0.9,
    media_id=uuid.uuid4(),
    public_point=None,
    cell=None,
    cell_resolution=None,
)


def test_the_lock_key_names_the_user_and_species() -> None:
    assert service.species_lock_key(USER_ID, SPECIES_ID) == f"journal:{USER_ID}:{SPECIES_ID}"


@pytest.mark.parametrize(
    ("facts", "worthy"),
    [
        (FACTS, True),
        (None, False),
        (replace(FACTS, is_deleted=True), False),
        (replace(FACTS, status=ObservationStatus.REJECTED), False),
        (replace(FACTS, status=ObservationStatus.EXPERT_REVIEW), False),
        (replace(FACTS, species_id=None), False),
        (replace(FACTS, category_code=None), False),
        # Hidden locations and private content still belong in the owner's journal.
        (replace(FACTS, visibility=ContentVisibility.PRIVATE), True),
    ],
)
def test_only_verified_live_observations_with_a_species_are_journal_worthy(
    facts: ProjectionFacts | None, worthy: bool
) -> None:
    assert service.is_journal_worthy(facts) is worthy


async def test_record_verified_refuses_facts_that_are_not_journal_worthy() -> None:
    with pytest.raises(ValueError, match="verified"):
        await service.record_verified(None, replace(FACTS, is_deleted=True))  # type: ignore[arg-type]


def test_the_owner_sees_every_visibility() -> None:
    assert frozenset(ContentVisibility) == service.OWNER_VISIBILITIES


class _BrokenFactory:
    """A session factory whose sessions fail to connect (an outage)."""

    def __call__(self) -> Any:
        return self

    async def __aenter__(self) -> Any:
        raise OperationalError("SELECT 1", {}, ConnectionRefusedError("refused"))

    async def __aexit__(self, *args: object) -> None:
        return None


class _ExplodingFactory(_BrokenFactory):
    """A session factory failing with a defect (not an outage)."""

    async def __aenter__(self) -> Any:
        msg = "a bug"
        raise RuntimeError(msg)


def _events() -> list[Any]:
    return [
        ObservationVerified(
            observation_id=OBSERVATION_ID,
            user_id=USER_ID,
            species_id=SPECIES_ID,
            category_code=None,
            verification_method="automatic",
            confidence_score=0.9,
            is_location_sensitive=False,
            observed_at=NOW,
            verified_at=NOW,
        ),
        ObservationDeleted(observation_id=OBSERVATION_ID, user_id=USER_ID, was_verified=True),
        ObservationVerificationRevoked(
            observation_id=OBSERVATION_ID,
            user_id=USER_ID,
            species_id=SPECIES_ID,
            reason="duplicate",
            original_observation_id=uuid.uuid4(),
            revoked_at=NOW,
        ),
    ]


@pytest.mark.parametrize("event", _events(), ids=lambda event: event.event_type)
async def test_an_outage_is_retried_with_a_safe_reason(settings: Settings, event: Any) -> None:
    deps = AgendaDeps(session_factory=_BrokenFactory(), settings=settings)  # type: ignore[arg-type]

    with pytest.raises(RetryRequested) as retry:
        await handle(envelope(event), deps=deps)

    assert retry.value.reason == "OperationalError: transient infrastructure error"
    assert retry.value.countdown == settings.outbox.retry_base_seconds


async def test_a_defect_is_not_retried(settings: Settings) -> None:
    deps = AgendaDeps(session_factory=_ExplodingFactory(), settings=settings)  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match="a bug"):
        await handle(envelope(_events()[0]), deps=deps)


async def test_events_outside_the_subscription_are_permanent_errors(settings: Settings) -> None:
    deps = AgendaDeps(session_factory=_BrokenFactory(), settings=settings)  # type: ignore[arg-type]
    rejected = ObservationRejected(
        observation_id=OBSERVATION_ID,
        user_id=USER_ID,
        rejection_reason="other",
        verification_method="automatic",
    )

    with pytest.raises(PermanentEventError, match=r"does not handle 'observation\.rejected'"):
        await handle(envelope(rejected), deps=deps)
