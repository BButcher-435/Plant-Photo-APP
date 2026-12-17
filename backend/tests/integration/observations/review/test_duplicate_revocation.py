"""Approving an original settles its later copies (duplicate revocation).

An observation reaches expert review with ``duplicate_conflict`` when a later
copy of its photo had already passed its own duplicate check. Approving the
earlier one (``approve`` or ``correct_and_approve``) rejects, in the same
transaction, every later copy its latest ``duplicate_check`` row names as a
conflict and that is still not deleted: a verified copy is revoked
(``observation.verification_revoked``), a copy still in expert review is
rejected (``observation.rejected``). Rejecting the original settles nothing.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.events.consumer import parse_envelope
from app.events.events import ObservationRejected, ObservationVerificationRevoked
from app.events.publisher import build_envelope
from app.modules.observations import review_router
from app.modules.observations.enums import (
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationMethod,
    VerificationStep,
)
from app.modules.observations.geo import generalize_location
from app.modules.observations.models import Observation
from app.modules.observations.verification.pipeline import sync_media_visibility
from tests.factories.media import create_processed_media
from tests.factories.observations import (
    SPIL_ALTITUDE_M,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
    create_observation,
)
from tests.factories.review import create_review_observation
from tests.factories.species import create_species
from tests.integration.observations.conftest import Account
from tests.integration.observations.helpers import load_observation
from tests.integration.observations.review.duplicates import (
    PRIVATE_BUCKET,
    PUBLIC_BUCKET,
    at,
    buckets,
    conflict_match,
    create_original,
    create_verified_copy,
    events_of,
    ignored_match,
    logs_of,
)
from tests.logs import capture_module_logs
from tests.privacy import assert_no_raw_location

URL = "/api/v1/review/observations"


def _assert_private(document: object) -> None:
    assert_no_raw_location(
        document, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )


async def _decide(
    client: httpx.AsyncClient,
    session: AsyncSession,
    account: Account,
    observation_id: uuid.UUID,
    **body: object,
) -> httpx.Response:
    version = (await load_observation(session, observation_id)).version_id
    return await client.post(
        f"{URL}/{observation_id}/decision",
        headers=account.headers,
        json={"version_id": version, **body},
    )


def _state(observation: Observation) -> tuple[Any, ...]:
    return (
        observation.status,
        observation.rejection_reason,
        observation.species_id,
        observation.verified_at,
        observation.verification_method,
        observation.is_location_sensitive,
        observation.location_visibility,
        observation.generalized_grid_id,
        observation.version_id,
    )


def _assert_rejected_as_copy(
    copy: Observation, *, original: Observation, expert: Account, settings: Settings
) -> None:
    """Rejected as a copy of ``original`` by ``expert``; location re-generalised fail closed."""
    assert copy.status is ObservationStatus.REJECTED
    assert copy.rejection_reason is RejectionReason.DUPLICATE
    assert copy.duplicate_of_id == original.id
    assert copy.species_id is None
    assert copy.verified_at is None
    assert copy.verification_method is VerificationMethod.EXPERT
    assert copy.verified_by_id == expert.id
    expected = generalize_location(
        latitude=SPIL_LATITUDE,
        longitude=SPIL_LONGITUDE,
        altitude_m=SPIL_ALTITUDE_M,
        requested=copy.requested_location_visibility,
        is_sensitive=True,
        geo=settings.geo,
    )
    assert copy.is_location_sensitive is True
    assert copy.location_visibility is expected.location_visibility
    assert copy.generalized_grid_id == expected.grid_id
    assert copy.grid_resolution == expected.grid_resolution <= 6
    assert copy.public_altitude_m is None


@pytest.mark.parametrize("action", ["approve", "correct_and_approve"])
async def test_approving_the_original_revokes_its_later_verified_copy(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
    action: str,
) -> None:
    predicted = await create_species(session)
    corrected = await create_species(session)
    copy_photo = await create_processed_media(
        session,
        owner_id=stranger.id,
        seed=61,
        visibility=ContentVisibility.PUBLIC,
        settings=api_settings,
    )
    # Verified with an exact public location: the revocation must generalise it.
    copy = await create_verified_copy(
        session,
        user_id=stranger.id,
        species_id=predicted.id,
        media_id=copy_photo.media_id,
        created_at=at(5),
    )
    assert copy.location_visibility is LocationVisibility.EXACT
    original_photo = await create_processed_media(
        session, owner_id=observer.id, seed=62, settings=api_settings
    )
    original = await create_original(
        session,
        user_id=observer.id,
        media_id=original_photo.media_id,
        matches=[conflict_match(copy)],
        predicted_species_id=predicted.id,
    )
    version_before = (await load_observation(session, copy.id)).version_id
    assert await buckets(session, copy_photo.media_id) == PUBLIC_BUCKET
    body: dict[str, object] = {"action": action}
    if action == "correct_and_approve":
        body["species_id"] = str(corrected.id)

    response = await _decide(client, session, expert, original.id, **body)

    assert response.status_code == 200, response.text
    document = response.json()
    assert document["status"] == "verified"
    assert document["duplicate_copies"] == [{"observation_id": str(copy.id), "action": "revoked"}]
    _assert_private(document)

    stored = await load_observation(session, copy.id)
    _assert_rejected_as_copy(stored, original=original, expert=expert, settings=api_settings)
    assert stored.location_visibility is LocationVisibility.GENERALIZED
    assert stored.version_id == version_before + 1

    (log,) = await logs_of(session, copy.id)
    assert (log.attempt, log.seq, log.step, log.rule_name, log.outcome, log.actor_id) == (
        1,
        0,
        VerificationStep.EXPERT_DECISION,
        "duplicate_revocation",
        StepOutcome.FAILED,
        expert.id,
    )
    assert log.details == {
        "action": "revoke",
        "original_observation_id": str(original.id),
        "species_id": str(predicted.id),
        "previous_status": "verified",
    }

    (decided,) = await events_of(session, original.id)
    (revoked,) = await events_of(session, copy.id)
    assert decided.event_type == "observation.verified"
    assert revoked.event_type == "observation.verification_revoked"
    assert revoked.payload == {
        "observation_id": str(copy.id),
        "user_id": str(stranger.id),
        # The copy's own species, whatever the original was approved as.
        "species_id": str(predicted.id),
        "reason": "duplicate",
        "original_observation_id": str(original.id),
        "revoked_at": decided.payload["verified_at"],
    }
    assert revoked.headers["causation_id"] == str(decided.id)
    assert revoked.headers["correlation_id"] == decided.headers["correlation_id"]
    _, event = parse_envelope(build_envelope(revoked))
    assert isinstance(event, ObservationVerificationRevoked)
    _assert_private([decided.payload, revoked.payload])

    # The response came after the photos moved: the copy's photo is private again.
    assert await buckets(session, copy_photo.media_id) == PRIVATE_BUCKET
    assert await buckets(session, original_photo.media_id) == PUBLIC_BUCKET
    hidden = await client.get(f"/api/v1/observations/{copy.id}", headers=observer.headers)
    assert hidden.status_code == 404


async def test_approving_rejects_a_later_copy_still_waiting_for_review(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
    other_expert: Account,
) -> None:
    species = await create_species(session)
    # A photo left in the public bucket, to see it moved back.
    copy_photo = await create_processed_media(
        session,
        owner_id=stranger.id,
        seed=63,
        visibility=ContentVisibility.PUBLIC,
        settings=api_settings,
    )
    copy = await create_review_observation(
        session,
        user_id=stranger.id,
        media_id=copy_photo.media_id,
        predicted_species_id=species.id,
        created_at=at(5),
    )
    original = await create_original(
        session,
        user_id=observer.id,
        matches=[conflict_match(copy)],
        predicted_species_id=species.id,
    )

    response = await _decide(client, session, expert, original.id, action="approve")

    assert response.status_code == 200, response.text
    assert response.json()["duplicate_copies"] == [
        {"observation_id": str(copy.id), "action": "rejected"}
    ]
    stored = await load_observation(session, copy.id)
    _assert_rejected_as_copy(stored, original=original, expert=expert, settings=api_settings)
    logs = await logs_of(session, copy.id)
    # Its own trail (attempt 1, seq 0..5), then the revocation row.
    assert [(log.attempt, log.seq) for log in logs][-2:] == [(1, 5), (1, 6)]
    assert logs[-1].rule_name == "duplicate_revocation"
    assert logs[-1].outcome is StepOutcome.FAILED
    assert logs[-1].actor_id == expert.id
    assert logs[-1].details == {
        "action": "revoke",
        "original_observation_id": str(original.id),
        "species_id": None,
        "previous_status": "expert_review",
    }
    (decided,) = await events_of(session, original.id)
    (rejected,) = await events_of(session, copy.id)
    # Never verified, so a rejection rather than a revocation.
    assert rejected.event_type == "observation.rejected"
    assert rejected.payload == {
        "observation_id": str(copy.id),
        "user_id": str(stranger.id),
        "rejection_reason": "duplicate",
        "verification_method": "expert",
    }
    assert rejected.headers["causation_id"] == str(decided.id)
    _, event = parse_envelope(build_envelope(rejected))
    assert isinstance(event, ObservationRejected)
    assert await buckets(session, copy_photo.media_id) == PRIVATE_BUCKET

    # The copy has left the queue; nobody can decide it any more.
    queue = await client.get("/api/v1/review/queue", headers=other_expert.headers)
    assert queue.status_code == 200
    assert str(copy.id) not in {item["observation_id"] for item in queue.json()["items"]}
    late = await client.post(
        f"{URL}/{copy.id}/decision",
        headers=other_expert.headers,
        json={"action": "approve", "version_id": stored.version_id},
    )
    assert late.status_code == 404
    assert late.json()["code"] == "observation_not_found"


async def test_rejecting_the_original_revokes_nothing(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
) -> None:
    species = await create_species(session)
    copy_photo = await create_processed_media(
        session,
        owner_id=stranger.id,
        seed=64,
        visibility=ContentVisibility.PUBLIC,
        settings=api_settings,
    )
    verified = await create_verified_copy(
        session,
        user_id=stranger.id,
        species_id=species.id,
        media_id=copy_photo.media_id,
        created_at=at(5),
    )
    waiting = await create_review_observation(
        session, user_id=stranger.id, predicted_species_id=species.id, created_at=at(6)
    )
    original = await create_original(
        session,
        user_id=observer.id,
        matches=[conflict_match(verified), conflict_match(waiting)],
        predicted_species_id=species.id,
    )
    before = {
        copy.id: _state(await load_observation(session, copy.id)) for copy in (verified, waiting)
    }

    response = await _decide(
        client, session, expert, original.id, action="reject", rejection_reason="duplicate"
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "rejected"
    assert response.json()["duplicate_copies"] == []
    for copy in (verified, waiting):
        assert _state(await load_observation(session, copy.id)) == before[copy.id]
        assert await events_of(session, copy.id) == []
    assert await logs_of(session, verified.id) == []
    assert await buckets(session, copy_photo.media_id) == PUBLIC_BUCKET


async def test_deleted_ignored_unnamed_and_earlier_observations_are_untouched(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
) -> None:
    species = await create_species(session)
    earlier = await create_verified_copy(
        session, user_id=stranger.id, species_id=species.id, created_at=at(-5)
    )
    deleted = await create_verified_copy(
        session, user_id=stranger.id, species_id=species.id, created_at=at(5), deleted=True
    )
    ignored = await create_verified_copy(
        session, user_id=stranger.id, species_id=species.id, created_at=at(6)
    )
    unnamed = await create_verified_copy(
        session, user_id=stranger.id, species_id=species.id, created_at=at(7)
    )
    already_rejected = await create_observation(
        session,
        user_id=stranger.id,
        status=ObservationStatus.REJECTED,
        rejection_reason=RejectionReason.MISIDENTIFIED,
        category_code="flower",
        created_at=at(8),
    )
    original = await create_original(
        session,
        user_id=observer.id,
        matches=[
            # A copy before the original is never a later copy, whatever the row says.
            conflict_match(earlier),
            conflict_match(deleted),
            # Judged not to count (it was rejected when the check ran).
            ignored_match(ignored, "later", status="rejected"),
            conflict_match(already_rejected, status="expert_review"),
        ],
        predicted_species_id=species.id,
    )
    untouched = (earlier, deleted, ignored, unnamed, already_rejected)
    before = {
        observation.id: _state(await load_observation(session, observation.id))
        for observation in untouched
    }

    response = await _decide(client, session, expert, original.id, action="approve")

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "verified"
    assert response.json()["duplicate_copies"] == []
    for observation in untouched:
        assert _state(await load_observation(session, observation.id)) == before[observation.id]
        assert await events_of(session, observation.id) == []
        assert await logs_of(session, observation.id) == []
    assert [event.event_type for event in await events_of(session, original.id)] == [
        "observation.verified"
    ]


async def test_every_later_copy_is_settled_in_creation_order(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
) -> None:
    species = await create_species(session)
    last = await create_verified_copy(
        session, user_id=stranger.id, species_id=species.id, created_at=at(30)
    )
    first = await create_review_observation(
        session, user_id=stranger.id, predicted_species_id=species.id, created_at=at(10)
    )
    middle = await create_verified_copy(
        session, user_id=observer.id, species_id=species.id, created_at=at(20)
    )
    original = await create_original(
        session,
        user_id=observer.id,
        matches=[conflict_match(last), conflict_match(first), conflict_match(middle)],
        predicted_species_id=species.id,
    )

    response = await _decide(client, session, expert, original.id, action="approve")

    assert response.status_code == 200, response.text
    assert response.json()["duplicate_copies"] == [
        {"observation_id": str(first.id), "action": "rejected"},
        {"observation_id": str(middle.id), "action": "revoked"},
        {"observation_id": str(last.id), "action": "revoked"},
    ]
    for copy in (first, middle, last):
        stored = await load_observation(session, copy.id)
        _assert_rejected_as_copy(stored, original=original, expert=expert, settings=api_settings)
    (decided,) = await events_of(session, original.id)
    recorded = [
        (event.event_type, event.payload["observation_id"])
        for copy in (first, middle, last)
        for event in await events_of(session, copy.id)
    ]
    assert recorded == [
        ("observation.rejected", str(first.id)),
        ("observation.verification_revoked", str(middle.id)),
        ("observation.verification_revoked", str(last.id)),
    ]
    events = [
        event for copy in (first, middle, last) for event in await events_of(session, copy.id)
    ]
    # Recorded after the original's event, in locking order (UUIDv7 ids).
    assert [event.id for event in events] == sorted(event.id for event in events)
    assert all(event.id > decided.id for event in events)
    assert {event.headers["causation_id"] for event in events} == {str(decided.id)}


async def test_copies_are_settled_when_the_last_attempt_ended_in_retries_exhausted(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
) -> None:
    """A later rule of the last attempt failed: the aggregate lost ``duplicate_conflict``,
    but the attempt's duplicate check still named the accepted copy."""
    species = await create_species(session)
    copy = await create_verified_copy(
        session, user_id=stranger.id, species_id=species.id, created_at=at(5)
    )
    original = await create_original(
        session,
        user_id=observer.id,
        matches=[conflict_match(copy)],
        predicted_species_id=species.id,
        reasons=("retries_exhausted",),
        attempts=2,
    )

    response = await _decide(client, session, expert, original.id, action="approve")

    assert response.status_code == 200, response.text
    assert response.json()["duplicate_copies"] == [
        {"observation_id": str(copy.id), "action": "revoked"}
    ]
    stored = await load_observation(session, copy.id)
    _assert_rejected_as_copy(stored, original=original, expert=expert, settings=api_settings)


async def test_an_approval_without_conflicting_copies_settles_nothing(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
) -> None:
    species = await create_species(session)
    bystander = await create_verified_copy(
        session, user_id=stranger.id, species_id=species.id, created_at=at(5)
    )
    original = await create_review_observation(
        session, user_id=observer.id, predicted_species_id=species.id, created_at=at(0)
    )
    before = _state(await load_observation(session, bystander.id))

    response = await _decide(client, session, expert, original.id, action="approve")

    assert response.status_code == 200, response.text
    assert response.json()["duplicate_copies"] == []
    assert _state(await load_observation(session, bystander.id)) == before


async def test_a_failed_photo_move_of_a_copy_is_logged_and_the_others_still_move(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
) -> None:
    species = await create_species(session)
    broken = await create_verified_copy(
        session, user_id=stranger.id, species_id=species.id, created_at=at(5)
    )
    photo = await create_processed_media(
        session,
        owner_id=stranger.id,
        seed=65,
        visibility=ContentVisibility.PUBLIC,
        settings=api_settings,
    )
    moved = await create_verified_copy(
        session,
        user_id=stranger.id,
        species_id=species.id,
        media_id=photo.media_id,
        created_at=at(6),
    )
    original = await create_original(
        session,
        user_id=observer.id,
        matches=[conflict_match(broken), conflict_match(moved)],
        predicted_species_id=species.id,
    )
    synced: list[uuid.UUID] = []

    async def sync(session_factory: Any, observation_id: uuid.UUID) -> bool:
        synced.append(observation_id)
        if observation_id == broken.id:
            raise ConnectionError
        return await sync_media_visibility(session_factory, observation_id)

    monkeypatch.setattr(review_router, "sync_media_visibility", sync)
    with capture_module_logs(review_router) as logs:
        response = await _decide(client, session, expert, original.id, action="approve")

    assert response.status_code == 200, response.text
    assert synced == [original.id, broken.id, moved.id]
    assert await buckets(session, photo.media_id) == PRIVATE_BUCKET
    (warning,) = [entry for entry in logs if entry["log_level"] == "warning"]
    assert warning["event"] == "review_media_visibility_failed"
    assert warning["observation_id"] == str(broken.id)
    assert warning["error_type"] == "ConnectionError"
    settled = [entry for entry in logs if entry["event"] == "duplicate_copy_settled"]
    assert [(entry["observation_id"], entry["action"]) for entry in settled] == [
        (str(broken.id), "revoked"),
        (str(moved.id), "revoked"),
    ]
    assert {entry["original_observation_id"] for entry in settled} == {str(original.id)}
    (reviewed,) = [entry for entry in logs if entry["event"] == "observation_reviewed"]
    assert reviewed["duplicate_copies"] == 2
    _assert_private(logs)
