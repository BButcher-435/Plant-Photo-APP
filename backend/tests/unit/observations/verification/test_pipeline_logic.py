"""Pure parts of the verification pipeline: the decision rule, the score, retries,
error classification, photo visibility and the dependency wiring."""

from __future__ import annotations

import uuid
from types import MappingProxyType
from typing import Any

import pytest
from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError
from PIL import Image
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.modules.media.enums import MediaPurpose
from app.modules.media.processing import ProcessedMedia
from app.modules.observations.enums import (
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationStep,
)
from app.modules.observations.verification import pipeline
from app.modules.observations.verification.classifier import MockClassifier
from app.modules.observations.verification.external import (
    DisabledExternalReference,
    MockExternalReference,
)
from app.modules.observations.verification.moderation import ContentModerationPipeline
from app.modules.observations.verification.pipeline import (
    Contribution,
    Decision,
    DecisionKind,
    VerificationDeps,
    aggregate_score,
    decide,
    desired_media_visibility,
    is_transient,
    media_facts,
    retry_countdown,
    uses_mock_classifier,
)
from app.modules.observations.verification.rules import (
    PluginLoadError,
    RuleRegistry,
    RuleResult,
    RuleUnavailableError,
)
from tests.factories.verification import ScriptedClassifier
from tests.unit.observations.verification.helpers import species_brief

SUGGESTED = uuid.uuid4()


def _decide(**overrides: Any) -> Decision:
    species = overrides.pop("decided", species_brief(id=SUGGESTED))
    values: dict[str, Any] = {
        "hard_failure": None,
        "retry_error": False,
        "media_unavailable": False,
        "attempt": 1,
        "max_attempts": 5,
        "decided": species,
        "suggested_species_id": SUGGESTED,
        "score": 0.95,
        "threshold": 0.8,
        "mock_in_production": False,
    }
    values.update(overrides)
    return decide(**values)


# --- decide -----------------------------------------------------------------------------------


def test_a_confident_matching_decision_verifies() -> None:
    decision = _decide()

    assert decision.kind is DecisionKind.VERIFIED
    assert decision.status is ObservationStatus.VERIFIED
    assert decision.species is not None
    assert decision.species.id == SUGGESTED
    assert (decision.reasons, decision.rejection_reason, decision.is_final) == ((), None, True)


def test_a_score_exactly_at_the_threshold_verifies() -> None:
    assert _decide(score=0.8).kind is DecisionKind.VERIFIED


def test_without_a_suggestion_a_confident_prediction_verifies() -> None:
    assert _decide(suggested_species_id=None).kind is DecisionKind.VERIFIED


def test_a_hard_failure_wins_over_everything() -> None:
    decision = _decide(
        hard_failure=RejectionReason.DUPLICATE, retry_error=True, media_unavailable=True
    )

    assert decision.kind is DecisionKind.REJECTED
    assert decision.status is ObservationStatus.REJECTED
    assert decision.rejection_reason is RejectionReason.DUPLICATE


@pytest.mark.parametrize(("attempt", "kind"), [(1, DecisionKind.RETRY), (4, DecisionKind.RETRY)])
def test_an_outage_retries_while_attempts_remain(attempt: int, kind: DecisionKind) -> None:
    decision = _decide(retry_error=True, attempt=attempt)

    assert decision.kind is kind
    assert decision.status is ObservationStatus.PENDING
    assert decision.is_final is False


@pytest.mark.parametrize("attempt", [5, 6])
def test_an_outage_on_the_last_attempt_goes_to_experts(attempt: int) -> None:
    decision = _decide(retry_error=True, attempt=attempt)

    assert decision.kind is DecisionKind.EXPERT_REVIEW
    assert decision.reasons == ("retries_exhausted",)


def test_an_unreadable_photo_goes_to_experts() -> None:
    assert _decide(media_unavailable=True).reasons == ("media_unavailable",)


@pytest.mark.parametrize(
    ("overrides", "reasons"),
    [
        ({"decided": None, "score": 0.0}, ("no_prediction", "low_confidence")),
        ({"decided": None, "score": 0.9}, ("no_prediction",)),
        ({"decided": species_brief()}, ("conflict",)),
        ({"decided": species_brief(), "score": 0.5}, ("conflict", "low_confidence")),
        ({"score": 0.79}, ("low_confidence",)),
        ({"score": None}, ("low_confidence",)),
        ({"mock_in_production": True}, ("mock_classifier",)),
        ({"mock_in_production": True, "score": 0.5}, ("low_confidence",)),
    ],
    ids=[
        "no-prediction",
        "no-prediction-high-score",
        "conflict",
        "conflict-low",
        "low",
        "no-score",
        "mock",
        "mock-but-low",
    ],
)
def test_every_applicable_review_reason_is_given(
    overrides: dict[str, Any], reasons: tuple[str, ...]
) -> None:
    decision = _decide(**overrides)

    assert decision.kind is DecisionKind.EXPERT_REVIEW
    assert decision.status is ObservationStatus.EXPERT_REVIEW
    assert decision.reasons == reasons
    assert decision.species is None


def test_reasons_asked_for_by_rules_prevent_an_automatic_verification() -> None:
    decision = _decide(review_reasons=("duplicate_conflict",))

    assert decision.kind is DecisionKind.EXPERT_REVIEW
    assert decision.reasons == ("duplicate_conflict",)
    assert decision.species is None


def test_rule_reasons_follow_the_built_in_ones_without_repetition() -> None:
    decision = _decide(score=0.5, review_reasons=("duplicate_conflict", "low_confidence"))

    assert decision.reasons == ("low_confidence", "duplicate_conflict")


def test_rule_reasons_never_outweigh_a_rejection_or_a_retry() -> None:
    rejected = _decide(
        hard_failure=RejectionReason.LOW_QUALITY, review_reasons=("duplicate_conflict",)
    )
    retried = _decide(retry_error=True, review_reasons=("duplicate_conflict",))

    assert rejected.kind is DecisionKind.REJECTED
    assert retried.kind is DecisionKind.RETRY


# --- Score and retries ------------------------------------------------------------------------


def test_the_score_is_the_weighted_mean_of_the_contributions() -> None:
    contributions = [
        Contribution("visual_recognition", 0.9, 0.5),
        Contribution("habitat_match", 0.0, 0.3),
        Contribution("external_reference", 1.0, 0.2),
    ]

    assert aggregate_score(contributions) == pytest.approx(0.65)
    assert aggregate_score(contributions[:1]) == pytest.approx(0.9)
    assert aggregate_score([]) is None


@pytest.mark.parametrize(
    ("attempt", "expected"), [(1, 10.0), (2, 20.0), (3, 40.0), (6, 320.0), (7, 600.0), (99, 600.0)]
)
def test_the_retry_countdown_doubles_up_to_the_maximum(attempt: int, expected: float) -> None:
    assert retry_countdown(attempt, base_seconds=10.0, max_seconds=600.0) == expected


def _client_error(status: int, code: str) -> ClientError:
    response: Any = {
        "Error": {"Code": code, "Message": "x"},
        "ResponseMetadata": {"HTTPStatusCode": status},
    }
    return ClientError(response, "GetObject")


@pytest.mark.parametrize(
    ("error", "transient"),
    [
        (OperationalError("SELECT 1", {}, OSError("connection refused")), True),
        (InterfaceError("SELECT 1", {}, OSError("closed")), True),
        (EndpointConnectionError(endpoint_url="http://s3"), True),
        (ConnectTimeoutError(endpoint_url="http://s3"), True),
        (RedisConnectionError("down"), True),
        (ConnectionResetError("reset"), True),
        (TimeoutError(), True),
        (_client_error(503, "ServiceUnavailable"), True),
        (_client_error(400, "SlowDown"), True),
        (_client_error(403, "AccessDenied"), False),
        (IntegrityError("INSERT", {}, Exception("duplicate")), False),
        (ValueError("bug"), False),
        (RuleUnavailableError("down"), False),
    ],
)
def test_transient_infrastructure_errors_are_recognised(
    error: BaseException, transient: bool
) -> None:
    assert is_transient(error) is transient


# --- Photo visibility -------------------------------------------------------------------------


_PUBLIC, _FOLLOWERS, _PRIVATE = (
    ContentVisibility.PUBLIC,
    ContentVisibility.FOLLOWERS,
    ContentVisibility.PRIVATE,
)


@pytest.mark.parametrize(
    ("status", "visibility", "deleted", "expected"),
    [
        (ObservationStatus.VERIFIED, _PUBLIC, False, _PUBLIC),
        (ObservationStatus.VERIFIED, _PUBLIC, True, _PRIVATE),
        (ObservationStatus.VERIFIED, _FOLLOWERS, False, _PRIVATE),
        (ObservationStatus.VERIFIED, _PRIVATE, False, _PRIVATE),
        (ObservationStatus.REJECTED, _PUBLIC, False, _PRIVATE),
        (
            ObservationStatus.EXPERT_REVIEW,
            _PUBLIC,
            False,
            _PRIVATE,
        ),
        (ObservationStatus.PENDING, _PUBLIC, False, _PRIVATE),
    ],
)
def test_only_verified_public_live_observations_have_public_photos(
    status: ObservationStatus,
    visibility: ContentVisibility,
    deleted: bool,
    expected: ContentVisibility,
) -> None:
    assert (
        desired_media_visibility(status=status, visibility=visibility, deleted=deleted) is expected
    )


# --- Wiring -----------------------------------------------------------------------------------


def test_media_facts_map_the_processing_result_field_by_field() -> None:
    image = Image.new("RGB", (8, 6))
    processed = ProcessedMedia(
        media_id=uuid.uuid4(),
        purpose=MediaPurpose.OBSERVATION,
        content_type="image/jpeg",
        sha256="ab" * 32,
        phash=-5,
        dhash=7,
        width=8,
        height=6,
        embedding=(1.0, 0.0),
        embedding_model_version="v1",
        image=image,
        variants=MappingProxyType({}),
        meets_min_size=False,
    )

    facts = media_facts(processed)

    assert (facts.media_id, facts.content_type, facts.sha256) == (
        processed.media_id,
        "image/jpeg",
        "ab" * 32,
    )
    assert (facts.phash, facts.dhash, facts.width, facts.height) == (-5, 7, 8, 6)
    assert facts.embedding == (1.0, 0.0)
    assert facts.image is image


def test_dependencies_are_loaded_from_the_settings(settings: Settings) -> None:
    deps = VerificationDeps.create(settings)

    assert isinstance(deps.classifier, MockClassifier)
    assert isinstance(deps.external_reference, MockExternalReference)
    assert deps.moderation.stage_names == ("integrity", "quality")
    assert deps.embedder.model_version == "v1"
    assert deps.rules.names()[0] == "content_moderation"
    assert deps.current_settings() is settings
    assert VerificationDeps.create().current_settings() is not None


def test_given_adapters_are_used_by_the_built_in_rules(settings: Settings) -> None:
    classifier = ScriptedClassifier([])
    deps = VerificationDeps.create(
        settings,
        classifier=classifier,
        external_reference=DisabledExternalReference(),
        moderation=ContentModerationPipeline([]),
    )

    visual = deps.rules.get("visual_recognition")
    assert visual._classifier is classifier  # type: ignore[attr-defined]
    assert isinstance(deps.external_reference, DisabledExternalReference)
    assert deps.moderation.stage_names == ()


def test_given_rules_replace_the_built_in_ones(settings: Settings) -> None:
    rules = RuleRegistry()

    assert VerificationDeps.create(settings, rules=rules).rules is rules


def test_a_bad_adapter_configuration_fails_when_the_dependencies_are_created(
    settings: Settings,
) -> None:
    broken = settings.model_copy(
        update={"verification": settings.verification.model_copy(update={"classifier": "nope"})}
    )

    with pytest.raises(PluginLoadError, match=r"unknown verification\.classifier"):
        VerificationDeps.create(broken)


def test_the_process_wide_dependencies_are_loaded_once() -> None:
    pipeline.default_deps.cache_clear()
    try:
        assert pipeline.default_deps() is pipeline.default_deps()
    finally:
        pipeline.default_deps.cache_clear()


def test_the_mock_classifier_is_detected_by_setting_or_by_instance(settings: Settings) -> None:
    mock_settings = settings
    real_settings = settings.model_copy(
        update={"verification": settings.verification.model_copy(update={"classifier": "a.b:C"})}
    )
    mock_deps = VerificationDeps.create(settings)
    real_deps = VerificationDeps.create(settings, classifier=ScriptedClassifier([]))

    assert uses_mock_classifier(mock_deps, mock_settings)
    assert uses_mock_classifier(mock_deps, real_settings)
    assert uses_mock_classifier(real_deps, mock_settings)
    assert not uses_mock_classifier(real_deps, real_settings)


def test_handling_results_and_error_rows_are_plain_values() -> None:
    assert {result.value for result in pipeline.HandlingResult} == {
        "verified",
        "rejected",
        "expert_review",
        "retry",
        "stale",
        "deleted",
        "already_handled",
        "not_claimable",
    }
    run = pipeline.AttemptRun()
    run.add_error(
        "visual_recognition",
        "1",
        VerificationStep.VISUAL_RECOGNITION,
        text="ClassifierUnavailableError: down",
        duration_ms=3,
        details={"on_error": "retry"},
    )
    (entry,) = run.entries
    assert (entry.outcome, entry.score, entry.weight) == (StepOutcome.ERROR, None, None)
    assert (run.errored_rules, run.last_error) == (
        ["visual_recognition"],
        "ClassifierUnavailableError: down",
    )


def test_a_duplicate_reference_is_read_from_the_rule_details() -> None:
    observation_id = uuid.uuid4()

    def result(value: Any) -> RuleResult:
        return RuleResult(
            outcome=StepOutcome.FAILED,
            score=None,
            explanation="duplicate",
            details={"duplicate_of_id": value},
            hard_failure=RejectionReason.DUPLICATE,
        )

    assert pipeline._duplicate_of(result(str(observation_id))) == observation_id
    assert pipeline._duplicate_of(result(None)) is None
    assert pipeline._duplicate_of(result("not-a-uuid")) is None
