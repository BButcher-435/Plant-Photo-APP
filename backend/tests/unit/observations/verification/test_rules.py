"""Rule value types, error texts and the ordered rule registry."""

from __future__ import annotations

import dataclasses
import math
import uuid
from datetime import UTC, datetime
from typing import Any, cast

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import jsoncodec
from app.core.config import Settings
from app.core.enums import LocationVisibility
from app.modules.observations.enums import RejectionReason, StepOutcome, VerificationStep
from app.modules.observations.geo import InvalidCoordinatesError
from app.modules.observations.models import VerificationLog
from app.modules.observations.verification import rules
from app.modules.observations.verification.rules import (
    DuplicateRuleError,
    InvalidComponentError,
    OnError,
    Prediction,
    RuleContext,
    RuleRegistry,
    RuleResult,
    RuleUnavailableError,
    UnknownRuleError,
    VerificationRule,
    ensure_json_safe,
    error_text,
    validate_rule,
)
from tests.unit.observations.verification.helpers import (
    RAW_LATITUDE,
    RAW_LONGITUDE,
    StubRule,
    media_facts,
    noise_image,
    rule_context,
    species_brief,
    unused_session,
)


def _registry(*names: str) -> RuleRegistry:
    return RuleRegistry(StubRule(name) for name in names)


# --- Column limits ---------------------------------------------------------------------------


def test_name_and_version_limits_match_the_verification_log_columns() -> None:
    columns = VerificationLog.__table__.c

    assert cast(sa.String, columns.rule_name.type).length == rules.NAME_MAX_LENGTH
    assert cast(sa.String, columns.rule_version.type).length == rules.VERSION_MAX_LENGTH


# --- Prediction ------------------------------------------------------------------------------


@pytest.mark.parametrize("confidence", [-0.01, 1.01, math.nan, math.inf, True, "0.5", None])
def test_prediction_rejects_confidences_outside_the_unit_interval(confidence: Any) -> None:
    with pytest.raises(ValueError, match="confidence"):
        Prediction(uuid.uuid4(), "Anemone coronaria", confidence)


@pytest.mark.parametrize("name", ["", "   ", 7])
def test_prediction_rejects_blank_or_non_string_names(name: Any) -> None:
    with pytest.raises(ValueError, match="scientific_name"):
        Prediction(uuid.uuid4(), name, 0.5)


def test_prediction_needs_an_id_or_a_name() -> None:
    with pytest.raises(ValueError, match="species_id or a scientific_name"):
        Prediction(None, None, 0.5)


def test_prediction_details_are_json_safe() -> None:
    species_id = uuid.uuid4()

    by_id = Prediction(species_id, None, 0.912345678).to_details()
    by_name = Prediction(None, "Anemone coronaria", 1).to_details()

    assert by_id == {"species_id": str(species_id), "scientific_name": None, "confidence": 0.9123}
    assert by_name == {
        "species_id": None,
        "scientific_name": "Anemone coronaria",
        "confidence": 1.0,
    }
    ensure_json_safe([by_id, by_name])


# --- MediaFacts and RuleContext --------------------------------------------------------------


def test_media_facts_repr_and_equality_ignore_the_image() -> None:
    facts = media_facts()
    same_facts_other_pixels = dataclasses.replace(facts, image=noise_image(seed=99))

    assert "image=" not in repr(facts)
    assert "PIL" not in repr(facts)
    assert "embedding=" not in repr(facts)
    assert facts == same_facts_other_pixels


def test_rule_context_repr_never_shows_the_raw_point(settings: Settings) -> None:
    ctx = rule_context(settings.verification)

    text = repr(ctx)

    assert "latitude" not in text
    assert "longitude" not in text
    assert str(RAW_LATITUDE)[:5] not in text
    assert str(RAW_LONGITUDE)[:5] not in text
    assert str(ctx.observation_id) in text


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [(91.25, RAW_LONGITUDE), (RAW_LATITUDE, -180.75), (math.nan, RAW_LONGITUDE), (True, 1.0)],
)
def test_rule_context_rejects_invalid_points_without_quoting_them(
    settings: Settings, latitude: Any, longitude: Any
) -> None:
    with pytest.raises(InvalidCoordinatesError) as caught:
        rule_context(settings.verification, latitude=latitude, longitude=longitude)

    message = str(caught.value)
    assert "91.25" not in message
    assert "180.75" not in message
    assert "27.44" not in message


@pytest.mark.parametrize("cell", [0, -1, 12345])
def test_rule_context_requires_an_h3_cell(settings: Settings, cell: int) -> None:
    with pytest.raises(ValueError, match="H3 cell"):
        rule_context(settings.verification, location_cell=cell)


def test_rule_context_tells_whether_the_location_is_hidden(settings: Settings) -> None:
    hidden = rule_context(settings.verification, location_visibility=LocationVisibility.HIDDEN)
    shown = rule_context(settings.verification, location_visibility=LocationVisibility.EXACT)

    assert hidden.is_location_hidden is True
    assert shown.is_location_hidden is False
    with pytest.raises(TypeError, match="location_visibility"):
        rule_context(settings.verification, location_visibility="hidden-ish")


@pytest.mark.parametrize("attempt", [0, -1, True, 1.0])
def test_rule_context_requires_a_positive_attempt(settings: Settings, attempt: Any) -> None:
    with pytest.raises(ValueError, match="attempt"):
        rule_context(settings.verification, attempt=attempt)


def test_rule_context_requires_an_aware_observation_time(settings: Settings) -> None:
    with pytest.raises(ValueError, match="timezone aware"):
        rule_context(settings.verification, observed_at=datetime(2026, 4, 12, 9, 30))  # noqa: DTZ001


def test_rule_context_is_extended_with_predictions_by_replace(settings: Settings) -> None:
    ctx = rule_context(settings.verification)
    brief = species_brief()
    prediction = Prediction(brief.id, None, 0.9)

    later = dataclasses.replace(ctx, predictions=(prediction,), candidate_species=brief)

    assert ctx.predictions == ()
    assert ctx.candidate_species is None
    assert later.predictions == (prediction,)
    assert later.candidate_species == brief
    assert (later.latitude, later.longitude) == (ctx.latitude, ctx.longitude)


def test_rule_context_is_immutable(settings: Settings) -> None:
    ctx = rule_context(settings.verification)

    with pytest.raises(dataclasses.FrozenInstanceError):
        ctx.attempt = 2  # type: ignore[misc]


# --- RuleResult ------------------------------------------------------------------------------


def test_rule_result_accepts_a_complete_result() -> None:
    prediction = Prediction(None, "Anemone coronaria", 0.7)

    result = RuleResult(
        outcome=StepOutcome.PASSED,
        score=0.7,
        explanation="top-1 above the minimum confidence",
        details={"predictions": [prediction.to_details()], "top_k": 3, "ok": True, "ratio": 0.5},
        predictions=(prediction,),
    )

    assert result.hard_failure is None
    assert jsoncodec.loads(jsoncodec.dumps(result.details)) == result.details


@pytest.mark.parametrize("score", [-0.1, 1.5, math.nan, math.inf, True])
def test_rule_result_rejects_scores_outside_the_unit_interval(score: Any) -> None:
    with pytest.raises(ValueError, match="score"):
        RuleResult(outcome=StepOutcome.PASSED, score=score, explanation="x")


@pytest.mark.parametrize("outcome", [StepOutcome.SKIPPED, StepOutcome.ERROR])
def test_skipped_and_error_results_have_no_score(outcome: StepOutcome) -> None:
    with pytest.raises(ValueError, match="no score"):
        RuleResult(outcome=outcome, score=0.5, explanation="x")
    assert RuleResult(outcome=outcome, score=None, explanation="x").score is None


@pytest.mark.parametrize(
    "outcome", [StepOutcome.PASSED, StepOutcome.INCONCLUSIVE, StepOutcome.SKIPPED]
)
def test_a_hard_failure_requires_the_failed_outcome(outcome: StepOutcome) -> None:
    with pytest.raises(ValueError, match="FAILED"):
        RuleResult(
            outcome=outcome, score=None, explanation="x", hard_failure=RejectionReason.DUPLICATE
        )

    failed = RuleResult(
        outcome=StepOutcome.FAILED,
        score=None,
        explanation="duplicate",
        hard_failure=RejectionReason.DUPLICATE,
    )
    assert failed.hard_failure is RejectionReason.DUPLICATE


def test_a_rule_result_may_ask_for_expert_review() -> None:
    result = RuleResult(
        outcome=StepOutcome.INCONCLUSIVE,
        score=None,
        explanation="a later copy was accepted",
        review_reasons=("duplicate_conflict",),
    )

    assert result.review_reasons == ("duplicate_conflict",)
    assert RuleResult(outcome=StepOutcome.PASSED, score=None, explanation="x").review_reasons == ()


@pytest.mark.parametrize(
    "reasons",
    [["duplicate_conflict"], ("Not Snake",), ("",), (7,), ("x" * 65,)],
    ids=["list", "not-snake-case", "empty", "number", "too-long"],
)
def test_review_reasons_are_a_tuple_of_snake_case_codes(reasons: Any) -> None:
    with pytest.raises(TypeError, match="review_reasons"):
        RuleResult(
            outcome=StepOutcome.INCONCLUSIVE, score=None, explanation="x", review_reasons=reasons
        )


def test_review_reasons_exclude_a_hard_failure_and_an_error() -> None:
    with pytest.raises(ValueError, match="both reject"):
        RuleResult(
            outcome=StepOutcome.FAILED,
            score=None,
            explanation="x",
            hard_failure=RejectionReason.DUPLICATE,
            review_reasons=("duplicate_conflict",),
        )
    with pytest.raises(ValueError, match="error result"):
        RuleResult(
            outcome=StepOutcome.ERROR,
            score=None,
            explanation="x",
            review_reasons=("duplicate_conflict",),
        )


def test_rule_result_rejects_plain_strings_for_enums() -> None:
    with pytest.raises(TypeError, match="StepOutcome"):
        RuleResult(outcome="passed", score=None, explanation="x")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="RejectionReason"):
        RuleResult(
            outcome=StepOutcome.FAILED,
            score=None,
            explanation="x",
            hard_failure="duplicate",  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    "details",
    [
        {"media_id": uuid.uuid4()},
        {"at": datetime(2026, 1, 1, tzinfo=UTC)},
        {"score": math.nan},
        {"nested": [{"value": math.inf}]},
        {1: "integer key"},
        {"raw": b"bytes"},
        {"set": {1, 2}},
    ],
)
def test_rule_result_details_must_be_plain_json(details: Any) -> None:
    with pytest.raises(TypeError, match="details"):
        RuleResult(outcome=StepOutcome.PASSED, score=None, explanation="x", details=details)


def test_rule_result_details_depth_is_bounded() -> None:
    deep: dict[str, Any] = {}
    node = deep
    for _ in range(rules.MAX_DETAILS_DEPTH + 1):
        node["child"] = {}
        node = node["child"]

    with pytest.raises(TypeError, match="nested deeper"):
        RuleResult(outcome=StepOutcome.PASSED, score=None, explanation="x", details=deep)


def test_rule_result_predictions_must_be_predictions() -> None:
    with pytest.raises(TypeError, match="Prediction"):
        RuleResult(
            outcome=StepOutcome.PASSED,
            score=None,
            explanation="x",
            predictions=({"species_id": None},),  # type: ignore[arg-type]
        )


# --- Error texts -----------------------------------------------------------------------------


def test_unavailable_error_text_is_the_fixed_message_with_the_status() -> None:
    plain = RuleUnavailableError("model server unreachable")
    with_status = RuleUnavailableError("model server unavailable", status_code=503)

    assert str(plain) == "model server unreachable"
    assert str(with_status) == "model server unavailable (HTTP 503)"
    assert error_text(plain) == "RuleUnavailableError: model server unreachable"
    assert error_text(with_status) == "RuleUnavailableError: model server unavailable (HTTP 503)"


def test_error_text_never_uses_the_text_of_other_exceptions() -> None:
    leaky = ValueError(f"lat={RAW_LATITUDE} lon={RAW_LONGITUDE} https://api.example.org/x?q=1")

    text = error_text(leaky)

    assert text == "ValueError: unexpected error"
    assert error_text(leaky, fallback="transient infrastructure error") == (
        "ValueError: transient infrastructure error"
    )


def test_error_text_is_redacted_and_bounded() -> None:
    redacted = error_text(KeyError(), fallback="failed [parameters: (38.5, 27.4)]")
    long_text = error_text(KeyError(), fallback="x" * 2000)

    assert "38.5" not in redacted
    assert "<redacted>" in redacted
    assert len(long_text) == rules.MAX_ERROR_TEXT_LENGTH


# --- Rule validation -------------------------------------------------------------------------


def test_a_valid_rule_satisfies_the_protocol() -> None:
    rule = StubRule("habitat_match")

    assert validate_rule(rule) is rule
    assert isinstance(rule, VerificationRule)


@pytest.mark.parametrize(
    "name", ["HabitatMatch", "1rule", "habitat-match", "", "a" * (rules.NAME_MAX_LENGTH + 1), 5]
)
def test_rules_need_a_snake_case_name(name: Any) -> None:
    with pytest.raises(InvalidComponentError, match="name"):
        validate_rule(StubRule(name))


@pytest.mark.parametrize("version", ["", " 1", "1 0", "v" * (rules.VERSION_MAX_LENGTH + 1), 1])
def test_rules_need_a_short_version(version: Any) -> None:
    with pytest.raises(InvalidComponentError, match="version"):
        validate_rule(StubRule("habitat_match", version=version))


def test_rules_need_a_verification_step() -> None:
    with pytest.raises(InvalidComponentError, match="VerificationStep"):
        validate_rule(StubRule("habitat_match", step="habitat_match"))


@pytest.mark.parametrize("step", sorted(rules.RESERVED_STEPS))
def test_rules_cannot_use_the_reserved_steps(step: VerificationStep) -> None:
    with pytest.raises(InvalidComponentError, match="reserved"):
        validate_rule(StubRule("habitat_match", step=step))


def test_rules_need_an_on_error_policy() -> None:
    with pytest.raises(InvalidComponentError, match="on_error"):
        validate_rule(StubRule("habitat_match", on_error="retry"))


def test_rules_need_an_async_evaluate() -> None:
    class SyncRule(StubRule):
        def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:  # type: ignore[override]
            return RuleResult(outcome=StepOutcome.PASSED, score=None, explanation="sync")

    class NoEvaluate:
        name = "no_evaluate"
        version = "1"
        step = VerificationStep.HABITAT_MATCH
        on_error = OnError.SKIP

    with pytest.raises(InvalidComponentError, match="async def evaluate"):
        validate_rule(SyncRule("sync_rule"))
    with pytest.raises(InvalidComponentError, match="async def evaluate"):
        validate_rule(NoEvaluate())


# --- Registry --------------------------------------------------------------------------------


def test_rules_run_in_registration_order() -> None:
    registry = _registry("content_moderation", "duplicate_check", "visual_recognition")

    assert registry.names() == ("content_moderation", "duplicate_check", "visual_recognition")
    assert [rule.name for rule in registry.rules()] == list(registry.names())
    assert len(registry) == 3


def test_register_after_inserts_directly_after_the_anchor() -> None:
    registry = _registry("content_moderation", "duplicate_check", "visual_recognition")

    registry.register(StubRule("nsfw_filter"), after="content_moderation")
    registry.register(StubRule("ai_generated"), after="content_moderation")
    registry.register(StubRule("weather_match"), after="visual_recognition")

    assert registry.names() == (
        "content_moderation",
        "ai_generated",
        "nsfw_filter",
        "duplicate_check",
        "visual_recognition",
        "weather_match",
    )


def test_register_after_an_unknown_rule_changes_nothing() -> None:
    registry = _registry("content_moderation")

    with pytest.raises(UnknownRuleError, match="no_such_rule"):
        registry.register(StubRule("nsfw_filter"), after="no_such_rule")

    assert registry.names() == ("content_moderation",)


def test_rule_names_are_unique() -> None:
    registry = _registry("duplicate_check")

    with pytest.raises(DuplicateRuleError, match="duplicate_check"):
        registry.register(StubRule("duplicate_check", version="2"))
    with pytest.raises(DuplicateRuleError):
        _registry("habitat_match", "habitat_match")

    assert len(registry) == 1


def test_register_validates_the_rule() -> None:
    registry = RuleRegistry()

    with pytest.raises(InvalidComponentError):
        registry.register(StubRule("bad", step=VerificationStep.AGGREGATE))

    assert len(registry) == 0


def test_replace_swaps_a_rule_in_place() -> None:
    registry = _registry("content_moderation", "habitat_match", "external_reference")
    original = registry.get("habitat_match")
    upgraded = StubRule("habitat_match", version="2")

    previous = registry.replace(upgraded)

    assert previous is original
    assert registry.names() == ("content_moderation", "habitat_match", "external_reference")
    assert registry.get("habitat_match") is upgraded
    with pytest.raises(UnknownRuleError):
        registry.replace(StubRule("not_registered"))


def test_get_and_membership() -> None:
    registry = _registry("habitat_match")

    assert "habitat_match" in registry
    assert "external_reference" not in registry
    assert 42 not in registry
    with pytest.raises(UnknownRuleError):
        registry.get("external_reference")


def test_rules_returns_a_snapshot() -> None:
    registry = _registry("content_moderation", "duplicate_check")
    snapshot = registry.rules()

    registry.register(StubRule("visual_recognition"))

    assert [rule.name for rule in snapshot] == ["content_moderation", "duplicate_check"]
    assert isinstance(snapshot, tuple)


async def test_registered_rules_are_evaluated_in_order(settings: Settings) -> None:
    registry = _registry("first_rule", "third_rule")
    registry.register(StubRule("second_rule"), after="first_rule")
    ctx = rule_context(settings.verification)

    explanations = [
        (await rule.evaluate(ctx, unused_session())).explanation for rule in registry.rules()
    ]

    assert explanations == ["first_rule", "second_rule", "third_rule"]


def test_ensure_json_safe_accepts_nested_plain_values() -> None:
    ensure_json_safe(
        {"a": [1, 2.5, "x", None, True, {"b": (3, 4)}], "c": {"d": {"e": []}}, "f": False}
    )
