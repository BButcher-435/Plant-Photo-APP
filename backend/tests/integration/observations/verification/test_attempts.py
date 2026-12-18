"""Attempts of the verification pipeline: retries, error policies, races and privacy.

Covers FOG-4 (a dependency outage keeps the observation and retries it with
backoff until it succeeds or the attempts run out), the claim-time
``retries_exhausted`` decision, results discarded because a newer attempt
owns the observation or because it was deleted meanwhile, and that no raw
coordinate leaks into logs, events or errors.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from botocore.exceptions import EndpointConnectionError
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import db
from app.core.storage import ObjectNotFoundError
from app.modules.auth.models import User
from app.modules.media.enums import MediaStatus
from app.modules.media.service import MediaNotFoundError, MediaNotReadyError, get_media_brief
from app.modules.observations.enums import (
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationStep,
)
from app.modules.observations.verification import pipeline
from app.modules.observations.verification.classifier import ClassifierUnavailableError
from app.modules.observations.verification.external import ExternalReferenceUnavailableError
from app.modules.observations.verification.moderation import (
    ContentModerationPipeline,
    StageVerdict,
)
from app.modules.observations.verification.pipeline import (
    VERIFICATION_CONSUMER,
    HandlingResult,
    handle_observation_submitted,
)
from app.modules.observations.verification.rules import (
    OnError,
    Prediction,
    RuleContext,
    RuleResult,
    RuleUnavailableError,
)
from app.modules.species.service import SpeciesBrief
from app.workers.runtime import RetryRequested
from tests.factories.verification import (
    SPIL_POINT,
    ScriptedClassifier,
    ScriptedExternalReference,
    ScriptedStage,
    Submission,
    create_submission,
    is_processed,
    load_observation,
    matched_reference,
    outbox_events,
    set_observation,
    verification_logs,
)
from tests.integration.observations.verification.conftest import MakeDeps
from tests.logs import capture_module_logs
from tests.privacy import assert_no_raw_location


def _trail(logs: list[Any]) -> list[tuple[int, int, str, StepOutcome]]:
    return [(log.attempt, log.seq, log.rule_name, log.outcome) for log in logs]


async def _media_status(session: AsyncSession, media_id: uuid.UUID) -> MediaStatus:
    await session.commit()
    brief = await get_media_brief(session, media_id)
    await session.commit()
    assert brief is not None
    return brief.status


# --- Retries (FOG-4) --------------------------------------------------------------------------


async def test_an_unavailable_classifier_keeps_the_observation_and_retries_until_it_answers(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    classifier = ScriptedClassifier(
        ClassifierUnavailableError("model server unavailable", status_code=503),
        [Prediction(anemone.id, None, 0.9)],
    )
    deps = make_deps(classifier=classifier)
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    with pytest.raises(RetryRequested) as retry:
        await handle_observation_submitted(submission.envelope, deps=deps)

    reason = "ClassifierUnavailableError: model server unavailable (HTTP 503)"
    assert (retry.value.countdown, retry.value.reason) == (10.0, reason)
    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.PENDING
    assert observation.verification_attempts == 1
    assert observation.last_verification_error == reason
    assert observation.is_location_sensitive is True
    assert observation.predicted_species_id is None
    logs = await verification_logs(session, submission.observation_id)
    assert _trail(logs) == [
        (1, 0, "content_moderation", StepOutcome.PASSED),
        (1, 1, "duplicate_check", StepOutcome.PASSED),
        (1, 2, "visual_recognition", StepOutcome.ERROR),
        (1, 3, "aggregate", StepOutcome.ERROR),
    ]
    error = logs[2]
    assert (error.score, error.weight, error.explanation) == (None, None, reason)
    assert error.details == {"error_type": "ClassifierUnavailableError", "on_error": "retry"}
    assert logs[3].score is None
    assert logs[3].details["decision"] == "retry"
    assert logs[3].details["errors"] == ["visual_recognition"]
    # No decision yet: no event, no consumer claim (the retry must run).
    assert len(await outbox_events(session, submission.observation_id)) == 1
    assert not await is_processed(session, submission.event_id, VERIFICATION_CONSUMER)
    # The photo was processed and committed before the rules ran.
    assert await _media_status(session, submission.media_id) is MediaStatus.PROCESSED

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.VERIFIED
    observation = await load_observation(session, submission.observation_id)
    assert observation.verification_attempts == 2
    logs = await verification_logs(session, submission.observation_id)
    assert [log.seq for log in logs if log.attempt == 2] == [0, 1, 2, 3, 4, 5, 6]
    assert logs[-1].details["decision"] == "verified"
    assert await is_processed(session, submission.event_id, VERIFICATION_CONSUMER)
    assert classifier.calls == 2


@pytest.mark.parametrize("verification_overrides", [{"retry_max_seconds": 15.0}])
async def test_the_retry_backoff_doubles_up_to_the_maximum(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    classifier = ScriptedClassifier(ClassifierUnavailableError("model server unavailable"))
    deps = make_deps(classifier=classifier)
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    countdowns = []
    for _ in range(3):
        with pytest.raises(RetryRequested) as retry:
            await handle_observation_submitted(submission.envelope, deps=deps)
        countdowns.append(retry.value.countdown)

    # 10 * 2**0, then min(15, 10 * 2**1), min(15, 10 * 2**2).
    assert countdowns == [10.0, 15.0, 15.0]


@pytest.mark.parametrize("verification_overrides", [{"max_attempts": 2}])
async def test_on_the_last_attempt_an_outage_sends_the_observation_to_experts(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    reference = ScriptedExternalReference(ExternalReferenceUnavailableError("GBIF is down"))
    deps = make_deps(external_reference=reference)
    submission = await create_submission(session, user_id=author.id, suggested=anemone)
    with pytest.raises(RetryRequested):
        await handle_observation_submitted(submission.envelope, deps=deps)

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.EXPERT_REVIEW
    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.EXPERT_REVIEW
    assert observation.predicted_species_id == anemone.id
    assert observation.confidence_score == pytest.approx((0.45 + 0.3) / 0.8)
    assert observation.last_verification_error == (
        "ExternalReferenceUnavailableError: GBIF is down"
    )
    logs = await verification_logs(session, submission.observation_id)
    last = [log for log in logs if log.attempt == 2]
    assert [(log.rule_name, log.outcome) for log in last] == [
        ("content_moderation", StepOutcome.PASSED),
        ("duplicate_check", StepOutcome.PASSED),
        ("visual_recognition", StepOutcome.PASSED),
        ("habitat_match", StepOutcome.PASSED),
        ("location_consistency", StepOutcome.SKIPPED),
        ("external_reference", StepOutcome.ERROR),
        ("aggregate", StepOutcome.INCONCLUSIVE),
    ]
    assert last[-1].details["reasons"] == ["retries_exhausted"]
    (_, requested) = await outbox_events(session, submission.observation_id)
    assert requested.payload["reasons"] == ["retries_exhausted"]
    assert await is_processed(session, submission.event_id, VERIFICATION_CONSUMER)


@pytest.mark.parametrize("verification_overrides", [{"max_attempts": 1}])
async def test_on_the_last_attempt_the_remaining_rules_still_run_for_the_experts(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    classifier = ScriptedClassifier(ClassifierUnavailableError("model server unavailable"))
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    result = await handle_observation_submitted(
        submission.envelope, deps=make_deps(classifier=classifier)
    )

    assert result is HandlingResult.EXPERT_REVIEW
    logs = await verification_logs(session, submission.observation_id)
    assert [(log.rule_name, log.outcome) for log in logs] == [
        ("content_moderation", StepOutcome.PASSED),
        ("duplicate_check", StepOutcome.PASSED),
        ("visual_recognition", StepOutcome.ERROR),
        ("habitat_match", StepOutcome.SKIPPED),
        ("location_consistency", StepOutcome.SKIPPED),
        ("external_reference", StepOutcome.SKIPPED),
        ("aggregate", StepOutcome.INCONCLUSIVE),
    ]
    observation = await load_observation(session, submission.observation_id)
    # Visual recognition never produced a result: nothing to persist.
    assert observation.predicted_species_id is None
    assert observation.confidence_score is None


@pytest.mark.parametrize("verification_overrides", [{"max_attempts": 2}])
async def test_attempts_beyond_the_maximum_are_sent_to_experts_at_the_claim(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    classifier = ScriptedClassifier([Prediction(anemone.id, None, 0.9)])
    submission = await create_submission(session, user_id=author.id, suggested=anemone)
    # Two deliveries crashed after claiming (no finalise ran).
    await set_observation(
        session,
        submission.observation_id,
        status=ObservationStatus.PROCESSING,
        verification_attempts=2,
    )

    result = await handle_observation_submitted(
        submission.envelope, deps=make_deps(classifier=classifier)
    )

    assert result is HandlingResult.EXPERT_REVIEW
    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.EXPERT_REVIEW
    assert observation.verification_attempts == 3
    logs = await verification_logs(session, submission.observation_id)
    assert _trail(logs) == [(3, 0, "aggregate", StepOutcome.INCONCLUSIVE)]
    assert logs[0].details["reasons"] == ["retries_exhausted"]
    # Neither the photo nor the classifier was touched.
    assert classifier.calls == 0
    assert await _media_status(session, submission.media_id) is MediaStatus.UPLOADED
    (_, requested) = await outbox_events(session, submission.observation_id)
    assert requested.event_type == "observation.review_requested"
    assert await is_processed(session, submission.event_id, VERIFICATION_CONSUMER)


# --- Error policies ---------------------------------------------------------------------------


async def test_a_skipped_rule_is_logged_and_the_pipeline_continues(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    stage = ScriptedStage("nsfw", RuleUnavailableError("detector unavailable"))
    deps = make_deps(moderation=ContentModerationPipeline([stage]))
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.VERIFIED
    logs = await verification_logs(session, submission.observation_id)
    moderation = logs[0]
    assert (moderation.rule_name, moderation.outcome) == ("content_moderation", StepOutcome.ERROR)
    assert moderation.explanation == "RuleUnavailableError: detector unavailable"
    assert moderation.details["on_error"] == "skip"
    assert logs[-1].details["errors"] == ["content_moderation"]
    observation = await load_observation(session, submission.observation_id)
    assert observation.last_verification_error == "RuleUnavailableError: detector unavailable"


async def test_a_failing_moderation_stage_rejects_with_its_reason(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    stage = ScriptedStage(
        "nsfw", StageVerdict.fail(RejectionReason.INAPPROPRIATE, "inappropriate content")
    )
    deps = make_deps(moderation=ContentModerationPipeline([stage]))
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    assert await handle_observation_submitted(submission.envelope, deps=deps) is (
        HandlingResult.REJECTED
    )

    observation = await load_observation(session, submission.observation_id)
    assert observation.rejection_reason is RejectionReason.INAPPROPRIATE


async def test_a_storage_outage_during_processing_retries(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    author: User,
    anemone: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def storage_down(*args: Any, **kwargs: Any) -> Any:
        raise EndpointConnectionError(endpoint_url="http://storage.internal:9000/originals")

    monkeypatch.setattr(pipeline, "process_media", storage_down)
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    with pytest.raises(RetryRequested) as retry:
        await handle_observation_submitted(submission.envelope, deps=deps)

    reason = "EndpointConnectionError: transient infrastructure error"
    assert retry.value.reason == reason
    logs = await verification_logs(session, submission.observation_id)
    assert _trail(logs) == [
        (1, 0, "media_processing", StepOutcome.ERROR),
        (1, 1, "aggregate", StepOutcome.ERROR),
    ]
    assert logs[0].explanation == reason
    assert "storage.internal" not in json.dumps(logs[0].details)
    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.PENDING


@pytest.mark.parametrize(
    "error",
    [
        ObjectNotFoundError("ingested/observation/2026/04/x/y.jpg"),
        MediaNotFoundError(),
        MediaNotReadyError(),
    ],
    ids=["original-missing", "media-deleted", "media-not-confirmed"],
)
async def test_a_photo_that_cannot_be_read_goes_to_experts(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    submission: Submission,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    async def unavailable(*args: Any, **kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(pipeline, "process_media", unavailable)

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.EXPERT_REVIEW
    logs = await verification_logs(session, submission.observation_id)
    assert _trail(logs) == [
        (1, 0, "media_processing", StepOutcome.ERROR),
        (1, 1, "aggregate", StepOutcome.INCONCLUSIVE),
    ]
    assert logs[0].explanation == f"{type(error).__name__}: the photo is not available"
    assert logs[0].step is VerificationStep.CONTENT_MODERATION
    assert logs[1].details["reasons"] == ["media_unavailable"]
    assert "ingested/" not in json.dumps([logs[0].explanation, logs[0].details])


async def test_an_unexpected_rule_error_is_a_defect_and_propagates(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    class BrokenRule:
        name = "broken"
        version = "1"
        step = VerificationStep.HABITAT_MATCH
        on_error = OnError.RETRY

        async def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:
            msg = "a bug"
            raise ValueError(msg)

    deps = make_deps()
    deps.rules.register(BrokenRule())
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    with pytest.raises(ValueError, match="a bug"):
        await handle_observation_submitted(submission.envelope, deps=deps)

    # Left claimed: the message is dead-lettered and the reconcile task recovers it.
    observation = await load_observation(session, submission.observation_id)
    assert (observation.status, observation.verification_attempts) == (
        ObservationStatus.PROCESSING,
        1,
    )
    assert await verification_logs(session, submission.observation_id) == []


async def test_a_database_outage_at_the_claim_retries(
    deps: pipeline.VerificationDeps,
    session: AsyncSession,
    author: User,
    anemone: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def database_down(*args: Any, **kwargs: Any) -> Any:
        raise OperationalError("SELECT 1", {}, ConnectionRefusedError("refused"))

    monkeypatch.setattr(pipeline, "_claim", database_down)
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    with pytest.raises(RetryRequested) as retry:
        await handle_observation_submitted(submission.envelope, deps=deps)

    assert retry.value.reason == "OperationalError: transient infrastructure error"
    assert retry.value.countdown == 10.0


async def test_a_database_outage_while_finalising_writes_nothing_and_retries(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    author: User,
    anemone: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    finalise = pipeline._finalise

    async def database_down(*args: Any, **kwargs: Any) -> Any:
        raise OperationalError("UPDATE observations", {}, ConnectionResetError("reset"))

    monkeypatch.setattr(pipeline, "_finalise", database_down)
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    with pytest.raises(RetryRequested):
        await handle_observation_submitted(submission.envelope, deps=deps)

    observation = await load_observation(session, submission.observation_id)
    assert (observation.status, observation.verification_attempts) == (
        ObservationStatus.PROCESSING,
        1,
    )
    assert await verification_logs(session, submission.observation_id) == []

    monkeypatch.setattr(pipeline, "_finalise", finalise)
    assert await handle_observation_submitted(submission.envelope, deps=deps) is (
        HandlingResult.VERIFIED
    )
    logs = await verification_logs(session, submission.observation_id)
    assert {log.attempt for log in logs} == {2}


# --- Races ------------------------------------------------------------------------------------


class SideEffectRule:
    """A rule that changes the observation mid-run (another actor), then passes."""

    name = "side_effect"
    version = "1"
    step = VerificationStep.EXTERNAL_REFERENCE
    on_error = OnError.RETRY

    def __init__(self, session: AsyncSession, **values: Any) -> None:
        self._session = session
        self._values = values

    async def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:
        await set_observation(self._session, ctx.observation_id, **self._values)
        return RuleResult(outcome=StepOutcome.PASSED, score=None, explanation="changed")


@pytest.mark.parametrize(
    "change",
    [
        {"verification_attempts": 2},
        {"status": ObservationStatus.PENDING},
    ],
    ids=["newer-attempt", "status-changed"],
)
async def test_a_result_is_discarded_when_a_newer_attempt_owns_the_observation(
    session: AsyncSession,
    make_deps: MakeDeps,
    author: User,
    anemone: SpeciesBrief,
    change: dict[str, Any],
) -> None:
    deps = make_deps()
    deps.rules.register(SideEffectRule(session, **change))
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.STALE
    observation = await load_observation(session, submission.observation_id)
    assert observation.species_id is None
    assert await verification_logs(session, submission.observation_id) == []
    assert len(await outbox_events(session, submission.observation_id)) == 1
    assert not await is_processed(session, submission.event_id, VERIFICATION_CONSUMER)


async def test_an_observation_deleted_while_processing_is_never_decided(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    deps = make_deps()
    deps.rules.register(SideEffectRule(session, deleted_at=datetime.now(UTC)))
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.DELETED
    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.PROCESSING
    assert observation.species_id is None
    assert observation.verified_at is None
    logs = await verification_logs(session, submission.observation_id)
    assert [log.rule_name for log in logs] == [
        "content_moderation",
        "duplicate_check",
        "visual_recognition",
        "habitat_match",
        "location_consistency",
        "external_reference",
        "side_effect",
        "aggregate",
    ]
    assert (logs[-1].outcome, logs[-1].details) == (StepOutcome.SKIPPED, {"discarded": "deleted"})
    assert len(await outbox_events(session, submission.observation_id)) == 1
    assert await is_processed(session, submission.event_id, VERIFICATION_CONSUMER)
    # Redelivered later: nothing happens.
    assert await handle_observation_submitted(submission.envelope, deps=deps) is (
        HandlingResult.ALREADY_HANDLED
    )


# --- Privacy ----------------------------------------------------------------------------------


async def test_no_raw_coordinate_reaches_logs_events_or_errors(
    session: AsyncSession, make_deps: MakeDeps, author: User, anemone: SpeciesBrief
) -> None:
    classifier = ScriptedClassifier(
        ClassifierUnavailableError("model server unavailable"),
        [Prediction(anemone.id, None, 0.9)],
    )
    reference = ScriptedExternalReference(matched_reference())
    deps = make_deps(classifier=classifier, external_reference=reference)
    submission = await create_submission(session, user_id=author.id, suggested=anemone)

    with capture_module_logs(pipeline) as structured:
        with pytest.raises(RetryRequested) as retry:
            await handle_observation_submitted(submission.envelope, deps=deps)
        await handle_observation_submitted(submission.envelope, deps=deps)

    observation = await load_observation(session, submission.observation_id)
    logs = await verification_logs(session, submission.observation_id)
    events = await outbox_events(session, submission.observation_id)
    document = {
        "retry": retry.value.reason,
        "last_verification_error": observation.last_verification_error,
        "logs": [
            {"explanation": log.explanation, "details": log.details, "score": log.score}
            for log in logs
        ],
        "events": [{"payload": event.payload, "headers": event.headers} for event in events],
        "structured_logs": json.loads(json.dumps(structured, default=str)),
    }
    assert_no_raw_location(
        document,
        latitude=SPIL_POINT.latitude,
        longitude=SPIL_POINT.longitude,
        altitude_m=SPIL_POINT.altitude_m,
    )
    # The external source received the stored cell, never the point.
    assert reference.cells == [observation.generalized_grid_id]


async def test_the_raw_point_is_left_out_of_the_snapshot_repr(
    session: AsyncSession, author: User, worker_resources: Any
) -> None:
    submission = await create_submission(session, user_id=author.id)
    await session.commit()
    async with db.sessionmaker() as work:
        snapshot = await pipeline._load_snapshot(work, submission.observation_id)

    assert (snapshot.latitude, snapshot.longitude) == pytest.approx(
        (SPIL_POINT.latitude, SPIL_POINT.longitude)
    )
    assert str(SPIL_POINT.latitude)[:6] not in repr(snapshot)
    assert str(SPIL_POINT.longitude)[:6] not in repr(snapshot)


async def test_a_retry_fails_the_location_closed_until_the_species_is_verified(
    session: AsyncSession, make_deps: MakeDeps, author: User, common_species: SpeciesBrief
) -> None:
    classifier = ScriptedClassifier(
        ClassifierUnavailableError("model server unavailable"),
        [Prediction(common_species.id, None, 0.9)],
    )
    deps = make_deps(classifier=classifier)
    submission = await create_submission(session, user_id=author.id, suggested=common_species)
    before = await load_observation(session, submission.observation_id)
    assert (before.is_location_sensitive, before.location_visibility.value) == (False, "exact")

    with pytest.raises(RetryRequested):
        await handle_observation_submitted(submission.envelope, deps=deps)

    pending = await load_observation(session, submission.observation_id)
    assert pending.is_location_sensitive is True
    assert pending.location_visibility.value == "generalized"
    assert pending.grid_resolution == 6
    assert pending.public_altitude_m is None

    assert await handle_observation_submitted(submission.envelope, deps=deps) is (
        HandlingResult.VERIFIED
    )

    verified = await load_observation(session, submission.observation_id)
    assert verified.is_location_sensitive is False
    assert verified.location_visibility.value == "exact"
    assert verified.grid_resolution == 7
    assert verified.public_altitude_m == SPIL_POINT.altitude_m
