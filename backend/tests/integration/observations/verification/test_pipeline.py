"""The verification pipeline against PostgreSQL/PostGIS and S3: every decision path.

Each test stores a submitted observation (``tests.factories.verification``)
and runs one or more attempts with
``await handle_observation_submitted(envelope, deps=...)``, then reads the
observation, its ``verification_logs`` trail, the outbox and
``processed_events``.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

import h3
import pytest
from geoalchemy2.shape import to_shape
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Environment, Settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.storage import Bucket
from app.events.consumer import PermanentEventError
from app.events.enums import OutboxStatus
from app.modules.auth.models import User
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.service import get_media_brief
from app.modules.observations.enums import (
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationMethod,
    VerificationStep,
)
from app.modules.observations.verification import pipeline
from app.modules.observations.verification.classifier import ClassifierUnavailableError
from app.modules.observations.verification.external import ExternalReferenceResult
from app.modules.observations.verification.pipeline import (
    VERIFICATION_CONSUMER,
    HandlingResult,
    handle_observation_submitted,
)
from app.modules.observations.verification.rules import Prediction
from app.modules.species.service import SpeciesBrief
from app.workers.runtime import RetryRequested
from tests.factories.media import create_processed_media, image_bytes, reencoded
from tests.factories.species import create_species
from tests.factories.verification import (
    ANKARA_POINT,
    JULY_OBSERVED_AT,
    NEAR_POINT,
    SPIL_POINT,
    ScriptedClassifier,
    ScriptedExternalReference,
    create_submission,
    is_processed,
    load_observation,
    outbox_events,
    set_observation,
    verification_logs,
)
from tests.integration.observations.verification.conftest import MakeDeps
from tests.logs import capture_module_logs

# The steps the rules log under (location_consistency shares the habitat step).
STEPS = [
    "content_moderation",
    "duplicate_check",
    "visual_recognition",
    "habitat_match",
    "habitat_match",
    "external_reference",
]
# The rules whose scores enter the weighted mean.
SCORING_RULES = ["visual_recognition", "habitat_match", "external_reference"]


def _trail(logs: list[Any]) -> list[tuple[int, int, str, StepOutcome]]:
    return [(log.attempt, log.seq, log.rule_name, log.outcome) for log in logs]


async def _media_buckets(session: AsyncSession, media_id: uuid.UUID) -> frozenset[Bucket]:
    await session.commit()
    brief = await get_media_brief(session, media_id)
    await session.commit()
    assert brief is not None
    return brief.variant_buckets


# --- Verified ---------------------------------------------------------------------------------


async def test_a_confident_in_range_observation_is_verified_and_published(
    session: AsyncSession,
    worker_resources: Settings,
    deps: pipeline.VerificationDeps,
    author: User,
    anemone: SpeciesBrief,
) -> None:
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.VERIFIED
    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.VERIFIED
    assert observation.species_id == anemone.id
    assert observation.predicted_species_id == anemone.id
    assert observation.verification_method is VerificationMethod.AUTOMATIC
    assert observation.verified_at is not None
    assert observation.verification_attempts == 1
    # 0.9 * 0.5 (mock classifier) + 1.0 * 0.3 (inside, April) + 1.0 * 0.2 (mock reference).
    assert observation.confidence_score == pytest.approx(0.95)
    assert observation.rejection_reason is None
    # Anemone coronaria is endemic: generalised to its res-6 cell centre.
    assert observation.is_location_sensitive is True
    assert observation.location_visibility is LocationVisibility.GENERALIZED
    assert observation.grid_resolution == 6
    cell = h3.int_to_str(observation.generalized_grid_id)
    assert cell == h3.latlng_to_cell(SPIL_POINT.latitude, SPIL_POINT.longitude, 6)
    assert observation.public_location is not None
    public = to_shape(observation.public_location)
    assert (public.y, public.x) == pytest.approx(h3.cell_to_latlng(cell))
    assert observation.public_altitude_m is None

    logs = await verification_logs(session, submission.observation_id)
    assert _trail(logs) == [
        (1, 0, "content_moderation", StepOutcome.PASSED),
        (1, 1, "duplicate_check", StepOutcome.PASSED),
        (1, 2, "visual_recognition", StepOutcome.PASSED),
        (1, 3, "habitat_match", StepOutcome.PASSED),
        (1, 4, "location_consistency", StepOutcome.SKIPPED),
        (1, 5, "external_reference", StepOutcome.PASSED),
        (1, 6, "aggregate", StepOutcome.PASSED),
    ]
    by_rule = {log.rule_name: log for log in logs}
    assert [log.step.value for log in logs[:6]] == STEPS
    assert by_rule["visual_recognition"].weight == 0.5
    assert by_rule["visual_recognition"].score == pytest.approx(0.9)
    assert by_rule["habitat_match"].details == {
        "species_id": str(anemone.id),
        "inside": True,
        "distance_km": 0,
        "in_season": True,
        "max_distance_km": 50.0,
    }
    assert by_rule["content_moderation"].weight is None
    aggregate = by_rule["aggregate"]
    assert aggregate.step is VerificationStep.AGGREGATE
    assert aggregate.score == pytest.approx(0.95)
    assert aggregate.details["decision"] == "verified"
    assert aggregate.details["reasons"] == []
    assert aggregate.details["species_id"] == str(anemone.id)
    assert [item["rule"] for item in aggregate.details["contributions"]] == SCORING_RULES
    assert all(log.duration_ms is not None and log.duration_ms >= 0 for log in logs)

    (submitted, verified) = await outbox_events(session, submission.observation_id)
    assert submitted.id == submission.event_id
    assert verified.event_type == "observation.verified"
    assert verified.status is OutboxStatus.PENDING
    assert verified.payload == {
        "observation_id": str(submission.observation_id),
        "user_id": str(author.id),
        "species_id": str(anemone.id),
        "category_code": "flower",
        "verification_method": "automatic",
        "confidence_score": pytest.approx(0.95),
        "is_location_sensitive": True,
        "observed_at": "2026-04-12T09:30:00Z",
        "verified_at": verified.payload["verified_at"],
    }
    assert verified.headers["causation_id"] == str(submission.event_id)
    assert await is_processed(session, submission.event_id, VERIFICATION_CONSUMER)
    # Processed privately, published only after the verified commit.
    assert await _media_buckets(session, submission.media_id) == {Bucket.PUBLIC}


async def test_a_species_that_is_not_sensitive_keeps_the_requested_exact_location(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    author: User,
    common_species: SpeciesBrief,
) -> None:
    submission = await create_submission(session, user_id=author.id, suggested=common_species)

    assert await handle_observation_submitted(submission.envelope, deps=deps) is (
        HandlingResult.VERIFIED
    )

    observation = await load_observation(session, submission.observation_id)
    assert observation.is_location_sensitive is False
    assert observation.location_visibility is LocationVisibility.EXACT
    assert observation.grid_resolution == 7
    assert observation.public_location is not None
    public = to_shape(observation.public_location)
    assert (public.y, public.x) == pytest.approx((SPIL_POINT.latitude, SPIL_POINT.longitude))
    assert observation.public_altitude_m == SPIL_POINT.altitude_m


async def test_a_hidden_location_stays_hidden_after_verification(
    session: AsyncSession, deps: pipeline.VerificationDeps, author: User, anemone: SpeciesBrief
) -> None:
    submission = await create_submission(
        session, user_id=author.id, suggested=anemone, requested=LocationVisibility.HIDDEN
    )

    assert await handle_observation_submitted(submission.envelope, deps=deps) is (
        HandlingResult.VERIFIED
    )

    observation = await load_observation(session, submission.observation_id)
    assert observation.location_visibility is LocationVisibility.HIDDEN
    assert observation.public_location is None
    assert observation.grid_resolution == 6


async def test_no_region_of_a_hidden_location_is_sent_to_the_external_source(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    source = ScriptedExternalReference(
        ExternalReferenceResult(matched=True, score=1.0, source="scripted_reference")
    )
    deps = make_deps(external_reference=source)
    hidden = await create_submission(
        session, user_id=author.id, suggested=anemone, requested=LocationVisibility.HIDDEN, seed=41
    )
    generalized = await create_submission(
        session,
        user_id=author.id,
        suggested=anemone,
        requested=LocationVisibility.GENERALIZED,
        seed=42,
    )

    assert await handle_observation_submitted(hidden.envelope, deps=deps) is (
        HandlingResult.VERIFIED
    )

    assert source.calls == 0
    logs = await verification_logs(session, hidden.observation_id)
    external = next(log for log in logs if log.rule_name == "external_reference")
    assert external.outcome is StepOutcome.SKIPPED
    assert external.details["reason"] == "hidden_location"
    assert external.weight is None
    # The same species at a generalised location is cross-checked as usual.
    assert await handle_observation_submitted(generalized.envelope, deps=deps) is (
        HandlingResult.VERIFIED
    )
    assert source.calls == 1


@pytest.mark.parametrize("visibility", [ContentVisibility.FOLLOWERS, ContentVisibility.PRIVATE])
async def test_photos_of_verified_non_public_content_stay_private(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    author: User,
    anemone: SpeciesBrief,
    visibility: ContentVisibility,
) -> None:
    submission = await create_submission(
        session, user_id=author.id, suggested=anemone, visibility=visibility
    )

    assert await handle_observation_submitted(submission.envelope, deps=deps) is (
        HandlingResult.VERIFIED
    )

    assert await _media_buckets(session, submission.media_id) == {Bucket.ORIGINALS}


async def test_a_failed_publication_of_the_photo_is_logged_not_raised(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    author: User,
    anemone: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def unavailable(*args: Any, **kwargs: Any) -> bool:
        raise ConnectionError("storage down")

    monkeypatch.setattr(pipeline, "set_visibility", unavailable)
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    with capture_module_logs(pipeline) as logs:
        result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.VERIFIED
    assert {
        "event": "verification_media_visibility_failed",
        "observation_id": str(submission.observation_id),
        "error_type": "ConnectionError",
        "log_level": "warning",
    } in logs
    assert await _media_buckets(session, submission.media_id) == {Bucket.ORIGINALS}


async def test_the_relay_is_kicked_after_a_decision_when_enabled(
    session: AsyncSession,
    make_deps: MakeDeps,
    author: User,
    anemone: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kicks: list[Settings] = []

    def record_kick(settings: Settings) -> bool:
        kicks.append(settings)
        return True

    monkeypatch.setattr(pipeline, "request_relay_sync", record_kick)
    base = make_deps().current_settings()
    settings = base.model_copy(
        update={"outbox": base.outbox.model_copy(update={"kick_on_commit": True})}
    )
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    await handle_observation_submitted(submission.envelope, deps=make_deps(settings=settings))
    # A redelivery decides nothing and kicks nothing.
    await handle_observation_submitted(submission.envelope, deps=make_deps(settings=settings))

    assert kicks == [settings]


# --- Idempotency and claims -------------------------------------------------------------------


async def test_a_redelivered_envelope_changes_nothing(
    session: AsyncSession, deps: pipeline.VerificationDeps, author: User, anemone: SpeciesBrief
) -> None:
    submission = await create_submission(session, user_id=author.id, suggested=anemone)
    await handle_observation_submitted(submission.envelope, deps=deps)
    before = await load_observation(session, submission.observation_id)
    logs_before = await verification_logs(session, submission.observation_id)

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.ALREADY_HANDLED
    after = await load_observation(session, submission.observation_id)
    assert (after.verification_attempts, after.version_id, after.status) == (
        before.verification_attempts,
        before.version_id,
        before.status,
    )
    assert len(await verification_logs(session, submission.observation_id)) == len(logs_before)
    assert len(await outbox_events(session, submission.observation_id)) == 2


@pytest.mark.parametrize(
    "change",
    [
        {"status": ObservationStatus.EXPERT_REVIEW},
        {"status": ObservationStatus.REJECTED, "rejection_reason": RejectionReason.OTHER},
        {"deleted_at": datetime(2026, 5, 1, tzinfo=UTC)},
    ],
    ids=["decided", "rejected", "deleted"],
)
async def test_an_observation_decided_or_deleted_before_the_claim_is_only_marked_processed(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    author: User,
    anemone: SpeciesBrief,
    change: dict[str, Any],
) -> None:
    submission = await create_submission(session, user_id=author.id, suggested=anemone)
    await set_observation(session, submission.observation_id, **change)

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.NOT_CLAIMABLE
    observation = await load_observation(session, submission.observation_id)
    assert observation.verification_attempts == 0
    assert await verification_logs(session, submission.observation_id) == []
    assert await is_processed(session, submission.event_id, VERIFICATION_CONSUMER)


async def test_envelopes_of_other_events_are_rejected_permanently(
    deps: pipeline.VerificationDeps,
) -> None:
    envelope = {
        "event_id": str(uuid.uuid4()),
        "event_type": "observation.deleted",
        "event_version": 1,
        "aggregate_type": "observation",
        "aggregate_id": (observation_id := str(uuid.uuid4())),
        "payload": {
            "observation_id": observation_id,
            "user_id": str(uuid.uuid4()),
            "was_verified": False,
        },
        "headers": {},
        "occurred_at": "2026-04-12T09:30:00Z",
    }

    other_event = re.escape("does not handle 'observation.deleted'")
    with pytest.raises(PermanentEventError, match=other_event):
        await handle_observation_submitted(envelope, deps=deps)
    with pytest.raises(PermanentEventError, match="malformed event envelope"):
        await handle_observation_submitted({"event_id": "not-a-uuid"}, deps=deps)


# --- Rejections -------------------------------------------------------------------------------


async def test_a_photo_failing_moderation_is_rejected_and_its_location_fails_closed(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    author: User,
    common_species: SpeciesBrief,
) -> None:
    # The shorter side (200 px) is below media.min_image_side_px (320).
    submission = await create_submission(
        session, user_id=author.id, suggested=common_species, data=image_bytes(4, size=(300, 200))
    )

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.REJECTED
    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.REJECTED
    assert observation.rejection_reason is RejectionReason.LOW_QUALITY
    assert observation.verification_method is VerificationMethod.AUTOMATIC
    assert observation.species_id is None
    assert observation.predicted_species_id is None
    assert observation.confidence_score is None
    # Not verified: sensitive, hence generalised at res 6 although "exact" was asked.
    assert observation.is_location_sensitive is True
    assert observation.location_visibility is LocationVisibility.GENERALIZED
    assert observation.grid_resolution == 6

    logs = await verification_logs(session, submission.observation_id)
    assert _trail(logs) == [
        (1, 0, "content_moderation", StepOutcome.FAILED),
        (1, 1, "aggregate", StepOutcome.FAILED),
    ]
    assert logs[0].details["failed_stage"] == "quality"
    assert logs[1].details["rejection_reason"] == "low_quality"
    (_, rejected) = await outbox_events(session, submission.observation_id)
    assert rejected.event_type == "observation.rejected"
    assert rejected.payload == {
        "observation_id": str(submission.observation_id),
        "user_id": str(author.id),
        "rejection_reason": "low_quality",
        "verification_method": "automatic",
    }
    assert await is_processed(session, submission.event_id, VERIFICATION_CONSUMER)
    assert await _media_buckets(session, submission.media_id) == {Bucket.ORIGINALS}


async def test_an_undecodable_photo_is_rejected_by_media_processing(
    session: AsyncSession, deps: pipeline.VerificationDeps, author: User, anemone: SpeciesBrief
) -> None:
    # PNG bytes declared as JPEG: decoded strictly as JPEG, never sniffed.
    submission = await create_submission(
        session, user_id=author.id, suggested=anemone, data=image_bytes(5, fmt="PNG")
    )

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.REJECTED
    observation = await load_observation(session, submission.observation_id)
    assert observation.rejection_reason is RejectionReason.LOW_QUALITY
    logs = await verification_logs(session, submission.observation_id)
    assert _trail(logs) == [
        (1, 0, "media_processing", StepOutcome.FAILED),
        (1, 1, "aggregate", StepOutcome.FAILED),
    ]
    assert logs[0].step is VerificationStep.CONTENT_MODERATION
    assert logs[0].explanation == "unsupported format"
    assert logs[0].details == {"stage": "media_processing", "reason": "low_quality"}
    await session.commit()
    brief = await get_media_brief(session, submission.media_id)
    await session.commit()
    assert brief is not None
    assert brief.status is MediaStatus.UPLOADED


# --- Duplicates -------------------------------------------------------------------------------


async def test_a_copy_of_an_earlier_observation_is_rejected_as_its_duplicate(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    author: User,
    other_author: User,
    anemone: SpeciesBrief,
) -> None:
    first = await create_submission(session, user_id=author.id, suggested=anemone, seed=3)
    assert await handle_observation_submitted(first.envelope, deps=deps) is (
        HandlingResult.VERIFIED
    )
    copy = await create_submission(session, user_id=other_author.id, suggested=anemone, seed=3)

    result = await handle_observation_submitted(copy.envelope, deps=deps)

    assert result is HandlingResult.REJECTED
    observation = await load_observation(session, copy.observation_id)
    assert observation.rejection_reason is RejectionReason.DUPLICATE
    assert observation.duplicate_of_id == first.observation_id
    logs = await verification_logs(session, copy.observation_id)
    assert _trail(logs)[-2:] == [
        (1, 1, "duplicate_check", StepOutcome.FAILED),
        (1, 2, "aggregate", StepOutcome.FAILED),
    ]
    (match,) = logs[1].details["matches"]
    assert match["media_id"] == str(first.media_id)
    assert match["observation_id"] == str(first.observation_id)
    assert (match["kind"], match["purpose"], match["counted"]) == ("exact", "observation", True)
    assert (match["phash_distance"], match["dhash_distance"]) == (0, 0)
    assert logs[1].details["duplicate_of_id"] == str(first.observation_id)
    assert logs[2].details["duplicate_of_id"] == str(first.observation_id)


async def test_a_re_encoded_copy_is_a_near_duplicate(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    author: User,
    other_author: User,
    anemone: SpeciesBrief,
) -> None:
    first = await create_submission(session, user_id=author.id, suggested=anemone, seed=8)
    await handle_observation_submitted(first.envelope, deps=deps)
    copy = await create_submission(
        session,
        user_id=other_author.id,
        suggested=anemone,
        data=reencoded(8, "PNG"),
        content_type="image/png",
    )

    assert await handle_observation_submitted(copy.envelope, deps=deps) is (HandlingResult.REJECTED)

    logs = await verification_logs(session, copy.observation_id)
    (match,) = logs[1].details["matches"]
    assert (match["kind"], match["counted"]) == ("near", True)
    assert match["phash_distance"] <= 6
    assert match["dhash_distance"] <= 8


async def test_a_copy_verified_before_the_earlier_photo_was_processed_never_lets_both_pass(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    author: User,
    other_author: User,
    anemone: SpeciesBrief,
) -> None:
    earlier = await create_submission(session, user_id=author.id, suggested=anemone, seed=9)
    later = await create_submission(session, user_id=other_author.id, suggested=anemone, seed=9)
    # The later one happens to be processed first (the earlier attempt was
    # retried after a storage error, say): the earlier photo has no hashes
    # yet, so the later copy has nothing to compare with and passes.
    assert await handle_observation_submitted(later.envelope, deps=deps) is (
        HandlingResult.VERIFIED
    )

    result = await handle_observation_submitted(earlier.envelope, deps=deps)

    # Two live copies are never both verified automatically: experts decide.
    assert result is HandlingResult.EXPERT_REVIEW
    observation = await load_observation(session, earlier.observation_id)
    assert observation.status is ObservationStatus.EXPERT_REVIEW
    assert observation.species_id is None
    assert observation.duplicate_of_id is None
    logs = await verification_logs(session, earlier.observation_id)
    duplicate = next(log for log in logs if log.rule_name == "duplicate_check")
    assert duplicate.outcome is StepOutcome.INCONCLUSIVE
    (match,) = duplicate.details["matches"]
    assert match["observation_id"] == str(later.observation_id)
    assert match["observation_status"] == "verified"
    assert (match["counted"], match["conflict"], match["ignored_reason"]) == (False, True, None)
    assert logs[-1].details["reasons"] == ["duplicate_conflict"]
    (review,) = await outbox_events(
        session, earlier.observation_id, event_type="observation.review_requested"
    )
    assert review.payload["reasons"] == ["duplicate_conflict"]


async def test_a_copy_still_being_verified_is_waited_for_and_the_earlier_photo_wins(
    session: AsyncSession,
    make_deps: MakeDeps,
    author: User,
    other_author: User,
    anemone: SpeciesBrief,
) -> None:
    earlier = await create_submission(session, user_id=author.id, suggested=anemone, seed=12)
    later = await create_submission(session, user_id=other_author.id, suggested=anemone, seed=12)
    # The later copy is processed first and passes its duplicate check (the
    # earlier photo has no hashes yet), then the classifier fails: pending.
    flaky = make_deps(
        classifier=ScriptedClassifier(
            ClassifierUnavailableError("model server unavailable"),
            [Prediction(anemone.id, None, 0.9)],
        )
    )
    with pytest.raises(RetryRequested):
        await handle_observation_submitted(later.envelope, deps=flaky)
    deps = make_deps()

    # The earlier one sees the undecided copy: its outcome is not known, wait.
    with pytest.raises(RetryRequested) as retry:
        await handle_observation_submitted(earlier.envelope, deps=deps)

    reason = (
        "DuplicateCopyPendingError: a later observation with a copy of the photo is still "
        "being verified"
    )
    assert retry.value.reason == reason
    waiting = await load_observation(session, earlier.observation_id)
    assert waiting.status is ObservationStatus.PENDING
    assert waiting.last_verification_error == reason
    error = next(
        log
        for log in await verification_logs(session, earlier.observation_id)
        if log.rule_name == "duplicate_check"
    )
    assert error.outcome is StepOutcome.ERROR
    assert error.details == {"error_type": "DuplicateCopyPendingError", "on_error": "retry"}

    # The later copy's retry now sees the earlier photo and rejects itself...
    assert await handle_observation_submitted(later.envelope, deps=flaky) is (
        HandlingResult.REJECTED
    )
    rejected = await load_observation(session, later.observation_id)
    assert rejected.rejection_reason is RejectionReason.DUPLICATE
    assert rejected.duplicate_of_id == earlier.observation_id
    # ...and the earlier one, retried, ignores the rejected copy.
    assert await handle_observation_submitted(earlier.envelope, deps=deps) is (
        HandlingResult.VERIFIED
    )
    logs = await verification_logs(session, earlier.observation_id)
    duplicate = [log for log in logs if log.rule_name == "duplicate_check"][-1]
    assert duplicate.attempt == 2
    assert duplicate.outcome is StepOutcome.PASSED
    (match,) = duplicate.details["matches"]
    assert (match["observation_status"], match["counted"], match["ignored_reason"]) == (
        "rejected",
        False,
        "later",
    )


async def test_a_copy_of_a_deleted_observation_does_not_count(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    author: User,
    other_author: User,
    anemone: SpeciesBrief,
) -> None:
    first = await create_submission(session, user_id=author.id, suggested=anemone, seed=10)
    await handle_observation_submitted(first.envelope, deps=deps)
    await set_observation(session, first.observation_id, deleted_at=datetime.now(UTC))
    copy = await create_submission(session, user_id=other_author.id, suggested=anemone, seed=10)

    assert await handle_observation_submitted(copy.envelope, deps=deps) is (HandlingResult.VERIFIED)

    logs = await verification_logs(session, copy.observation_id)
    (match,) = logs[1].details["matches"]
    assert (match["counted"], match["ignored_reason"]) == (False, "deleted")


async def test_a_copy_of_an_unattached_upload_does_not_count(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    author: User,
    anemone: SpeciesBrief,
) -> None:
    # An observation photo that was processed but never became an observation.
    await create_processed_media(session, owner_id=author.id, seed=11)
    submission = await create_submission(session, user_id=author.id, suggested=anemone, seed=11)

    assert await handle_observation_submitted(submission.envelope, deps=deps) is (
        HandlingResult.VERIFIED
    )

    logs = await verification_logs(session, submission.observation_id)
    (match,) = logs[1].details["matches"]
    assert (match["observation_id"], match["ignored_reason"]) == (None, "no_observation")


async def test_a_copy_of_a_species_reference_image_is_rejected(
    session: AsyncSession, deps: pipeline.VerificationDeps, author: User, anemone: SpeciesBrief
) -> None:
    reference = await create_processed_media(
        session, purpose=MediaPurpose.SPECIES_REFERENCE, seed=12
    )
    submission = await create_submission(session, user_id=author.id, suggested=anemone, seed=12)

    assert await handle_observation_submitted(submission.envelope, deps=deps) is (
        HandlingResult.REJECTED
    )

    observation = await load_observation(session, submission.observation_id)
    assert observation.rejection_reason is RejectionReason.DUPLICATE
    assert observation.duplicate_of_id is None
    logs = await verification_logs(session, submission.observation_id)
    (match,) = logs[1].details["matches"]
    assert (match["media_id"], match["purpose"], match["counted"]) == (
        str(reference.media_id),
        "species_reference",
        True,
    )
    assert logs[1].explanation == "the photo duplicates a species reference image"


# --- Expert review ----------------------------------------------------------------------------


async def test_without_a_prediction_the_observation_goes_to_experts(
    session: AsyncSession, deps: pipeline.VerificationDeps, author: User
) -> None:
    submission = await create_submission(session, user_id=author.id)

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.EXPERT_REVIEW
    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.EXPERT_REVIEW
    assert observation.species_id is None
    assert observation.predicted_species_id is None
    assert observation.confidence_score == 0.0
    assert observation.verification_method is None
    assert observation.is_location_sensitive is True
    logs = await verification_logs(session, submission.observation_id)
    assert [(log.rule_name, log.outcome) for log in logs] == [
        ("content_moderation", StepOutcome.PASSED),
        ("duplicate_check", StepOutcome.PASSED),
        ("visual_recognition", StepOutcome.INCONCLUSIVE),
        ("habitat_match", StepOutcome.SKIPPED),
        ("location_consistency", StepOutcome.SKIPPED),
        ("external_reference", StepOutcome.SKIPPED),
        ("aggregate", StepOutcome.INCONCLUSIVE),
    ]
    assert logs[3].details == {"reason": "no_species"}
    assert logs[-1].details["reasons"] == ["no_prediction", "low_confidence"]
    (_, requested) = await outbox_events(session, submission.observation_id)
    assert requested.event_type == "observation.review_requested"
    assert requested.payload == {
        "observation_id": str(submission.observation_id),
        "user_id": str(author.id),
        "category_code": "flower",
        "reasons": ["no_prediction", "low_confidence"],
    }
    assert await is_processed(session, submission.event_id, VERIFICATION_CONSUMER)
    assert await _media_buckets(session, submission.media_id) == {Bucket.ORIGINALS}


async def test_a_prediction_contradicting_the_suggestion_is_a_conflict(
    session: AsyncSession,
    make_deps: MakeDeps,
    author: User,
    anemone: SpeciesBrief,
    common_species: SpeciesBrief,
) -> None:
    classifier = ScriptedClassifier([Prediction(common_species.id, None, 0.95)])
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    result = await handle_observation_submitted(
        submission.envelope, deps=make_deps(classifier=classifier)
    )

    assert result is HandlingResult.EXPERT_REVIEW
    observation = await load_observation(session, submission.observation_id)
    assert observation.predicted_species_id == common_species.id
    logs = await verification_logs(session, submission.observation_id)
    assert logs[-1].details["reasons"] == ["conflict"]
    assert classifier.requests[0]["suggested_species_id"] == anemone.id
    assert classifier.requests[0]["category_code"] == "flower"
    assert classifier.requests[0]["top_k"] == 5


async def test_far_outside_the_range_the_score_is_too_low(
    session: AsyncSession, deps: pipeline.VerificationDeps, author: User, anemone: SpeciesBrief
) -> None:
    submission = await create_submission(
        session, user_id=author.id, suggested=anemone, point=ANKARA_POINT
    )

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.EXPERT_REVIEW
    logs = await verification_logs(session, submission.observation_id)
    habitat = next(log for log in logs if log.rule_name == "habitat_match")
    assert habitat.outcome is StepOutcome.FAILED
    assert habitat.score == 0.0
    assert habitat.details["inside"] is False
    assert 400 < habitat.details["distance_km"] < 500
    assert isinstance(habitat.details["distance_km"], int)
    # 0.45 (visual) + 0 (habitat) + 0.2 (reference) out of 1.0.
    assert logs[-1].score == pytest.approx(0.65)
    assert logs[-1].details["reasons"] == ["low_confidence"]
    observation = await load_observation(session, submission.observation_id)
    assert observation.confidence_score == pytest.approx(0.65)
    assert observation.predicted_species_id == anemone.id


async def test_near_the_range_the_habitat_score_decays_with_distance(
    session: AsyncSession, deps: pipeline.VerificationDeps, author: User, anemone: SpeciesBrief
) -> None:
    submission = await create_submission(
        session, user_id=author.id, suggested=anemone, point=NEAR_POINT
    )

    await handle_observation_submitted(submission.envelope, deps=deps)

    logs = await verification_logs(session, submission.observation_id)
    habitat = next(log for log in logs if log.rule_name == "habitat_match")
    assert habitat.outcome is StepOutcome.INCONCLUSIVE
    distance_km = habitat.details["distance_km"]
    assert 15 <= distance_km <= 25
    assert habitat.score == pytest.approx(1 - distance_km / 50, abs=0.02)


async def test_out_of_season_the_habitat_score_is_halved(
    session: AsyncSession, deps: pipeline.VerificationDeps, author: User, anemone: SpeciesBrief
) -> None:
    submission = await create_submission(
        session, user_id=author.id, suggested=anemone, observed_at=JULY_OBSERVED_AT
    )

    await handle_observation_submitted(submission.envelope, deps=deps)

    logs = await verification_logs(session, submission.observation_id)
    habitat = next(log for log in logs if log.rule_name == "habitat_match")
    assert habitat.outcome is StepOutcome.INCONCLUSIVE
    assert habitat.score == 0.5
    assert (habitat.details["inside"], habitat.details["in_season"]) == (True, False)


async def test_a_name_only_prediction_is_resolved_through_the_encyclopedia(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    classifier = ScriptedClassifier([Prediction(None, "anemone  CORONARIA", 0.92)])
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    result = await handle_observation_submitted(
        submission.envelope, deps=make_deps(classifier=classifier)
    )

    assert result is HandlingResult.VERIFIED
    observation = await load_observation(session, submission.observation_id)
    assert observation.species_id == anemone.id
    logs = await verification_logs(session, submission.observation_id)
    visual = logs[2]
    assert visual.details["predictions"] == [
        {"species_id": None, "scientific_name": "anemone  CORONARIA", "confidence": 0.92}
    ]
    assert visual.details["decided_species_id"] == str(anemone.id)


@pytest.mark.parametrize(
    "prediction",
    [
        Prediction(None, "Nonexistens planta", 0.97),
        Prediction(uuid.UUID(int=7), None, 0.97),
    ],
    ids=["unknown-name", "unknown-id"],
)
async def test_an_unresolved_top_prediction_decides_no_species(
    session: AsyncSession,
    make_deps: MakeDeps,
    author: User,
    anemone: SpeciesBrief,
    prediction: Prediction,
) -> None:
    classifier = ScriptedClassifier([prediction, Prediction(anemone.id, None, 0.5)])
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    result = await handle_observation_submitted(
        submission.envelope, deps=make_deps(classifier=classifier)
    )

    assert result is HandlingResult.EXPERT_REVIEW
    observation = await load_observation(session, submission.observation_id)
    assert observation.predicted_species_id is None
    logs = await verification_logs(session, submission.observation_id)
    visual = logs[2]
    assert (visual.outcome, visual.score) == (StepOutcome.INCONCLUSIVE, 0.0)
    assert visual.details["predicted_species_id"] is None
    assert logs[-1].details["reasons"][0] == "no_prediction"


async def test_a_retired_species_is_never_decided(
    session: AsyncSession, make_deps: MakeDeps, author: User
) -> None:
    retired = await create_species(session, is_active=False)
    classifier = ScriptedClassifier([Prediction(retired.id, None, 0.99)])
    submission = await create_submission(session, user_id=author.id)

    await handle_observation_submitted(submission.envelope, deps=make_deps(classifier=classifier))

    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.EXPERT_REVIEW
    assert observation.predicted_species_id is None


async def test_a_prediction_below_the_minimum_confidence_is_recorded_but_not_decided(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    classifier = ScriptedClassifier([Prediction(anemone.id, None, 0.2)])
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    await handle_observation_submitted(submission.envelope, deps=make_deps(classifier=classifier))

    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.EXPERT_REVIEW
    assert observation.predicted_species_id == anemone.id
    logs = await verification_logs(session, submission.observation_id)
    assert (logs[2].outcome, logs[2].score) == (StepOutcome.INCONCLUSIVE, 0.2)
    assert logs[2].details["decided_species_id"] is None
    assert logs[3].details == {"reason": "no_species"}
    assert logs[-1].details["reasons"] == ["no_prediction", "low_confidence"]


async def test_the_mock_classifier_never_auto_verifies_in_production(
    session: AsyncSession,
    make_deps: MakeDeps,
    worker_resources: Settings,
    author: User,
    anemone: SpeciesBrief,
) -> None:
    production = worker_resources.model_copy(update={"environment": Environment.PRODUCTION})
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    result = await handle_observation_submitted(
        submission.envelope, deps=make_deps(settings=production)
    )

    assert result is HandlingResult.EXPERT_REVIEW
    logs = await verification_logs(session, submission.observation_id)
    assert logs[-1].details["reasons"] == ["mock_classifier"]
    assert logs[-1].score == pytest.approx(0.95)


async def test_a_real_classifier_auto_verifies_in_production(
    session: AsyncSession,
    make_deps: MakeDeps,
    worker_resources: Settings,
    author: User,
    anemone: SpeciesBrief,
) -> None:
    production = worker_resources.model_copy(
        update={
            "environment": Environment.PRODUCTION,
            "verification": worker_resources.verification.model_copy(
                update={"classifier": "tests.factories.verification:ScriptedClassifier"}
            ),
        }
    )
    classifier = ScriptedClassifier([Prediction(anemone.id, None, 0.9)])
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    result = await handle_observation_submitted(
        submission.envelope, deps=make_deps(settings=production, classifier=classifier)
    )

    assert result is HandlingResult.VERIFIED
