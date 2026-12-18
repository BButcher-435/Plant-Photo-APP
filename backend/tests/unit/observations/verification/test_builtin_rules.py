"""The built-in verification rules, without a database.

Rules that query the encyclopedia or the duplicate index are covered against
PostgreSQL in ``tests/integration/observations/verification``; here the
pure decision logic of each rule runs with adapter doubles, a stubbed
duplicate search and a session that fails if it is used.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import LocationVisibility
from app.modules.media.dedup import DuplicateKind, DuplicateMatch
from app.modules.media.enums import MediaPurpose
from app.modules.observations.enums import (
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationStep,
)
from app.modules.observations.verification import builtin_rules
from app.modules.observations.verification.builtin_rules import (
    DUPLICATE_OF_KEY,
    REASON_DUPLICATE_CONFLICT,
    ContentModerationRule,
    DuplicateCheckRule,
    DuplicateCopyPendingError,
    ExternalReferenceRule,
    HabitatMatchRule,
    MediaObservation,
    VisualRecognitionRule,
    build_rule_registry,
    habitat_score,
    ranked,
    resolve_top_prediction,
)
from app.modules.observations.verification.classifier import MockClassifier
from app.modules.observations.verification.external import (
    DisabledExternalReference,
    ExternalReferenceResult,
    GbifExternalReference,
    MockExternalReference,
)
from app.modules.observations.verification.moderation import (
    ContentModerationPipeline,
    StageVerdict,
)
from app.modules.observations.verification.rules import (
    OnError,
    Prediction,
    RuleRegistry,
    RuleUnavailableError,
    error_text,
    validate_rule,
)
from tests.factories.verification import (
    ScriptedClassifier,
    ScriptedExternalReference,
    ScriptedStage,
)
from tests.unit.observations.verification.helpers import (
    RAW_CELL,
    rule_context,
    species_brief,
    unused_session,
)


def _moderation(*verdicts: StageVerdict) -> ContentModerationPipeline:
    return ContentModerationPipeline(
        [ScriptedStage(f"stage_{index}", verdict) for index, verdict in enumerate(verdicts)]
    )


async def _no_observations(
    session: AsyncSession, media_ids: Collection[uuid.UUID]
) -> Mapping[uuid.UUID, MediaObservation]:
    return {}


def test_the_registry_holds_the_six_rules_in_contract_order() -> None:
    registry = build_rule_registry(
        moderation=_moderation(),
        classifier=MockClassifier(confidence=0.9),
        external_reference=MockExternalReference(),
        lookup=_no_observations,
    )

    assert isinstance(registry, RuleRegistry)
    assert registry.names() == (
        "content_moderation",
        "duplicate_check",
        "visual_recognition",
        "habitat_match",
        "location_consistency",
        "external_reference",
    )
    rules = registry.rules()
    assert [rule.step for rule in rules] == [
        VerificationStep.CONTENT_MODERATION,
        VerificationStep.DUPLICATE_CHECK,
        VerificationStep.VISUAL_RECOGNITION,
        VerificationStep.HABITAT_MATCH,
        VerificationStep.HABITAT_MATCH,
        VerificationStep.EXTERNAL_REFERENCE,
    ]
    assert [rule.on_error for rule in rules] == [
        OnError.SKIP,
        OnError.RETRY,
        OnError.RETRY,
        OnError.RETRY,
        OnError.SKIP,
        OnError.RETRY,
    ]
    for rule in rules:
        assert validate_rule(rule) is rule
    # A rule's version changes with its behaviour: v2 of the duplicate check
    # weighs later copies by their state, v2 of the external reference never
    # sends a hidden location's cell.
    assert [rule.version for rule in rules] == ["1", "2", "1", "1", "1", "2"]


def test_rule_names_are_the_keys_of_the_default_weights(settings: Settings) -> None:
    assert set(settings.verification.weights) == {
        builtin_rules.VISUAL_RECOGNITION_RULE,
        builtin_rules.HABITAT_MATCH_RULE,
        builtin_rules.EXTERNAL_REFERENCE_RULE,
    }


# --- Content moderation ---------------------------------------------------------------------


async def test_moderation_passes_without_a_score(settings: Settings) -> None:
    rule = ContentModerationRule(_moderation(StageVerdict.ok("fine", {"check": "x"})))

    result = await rule.evaluate(rule_context(settings.verification), unused_session())

    assert (result.outcome, result.score, result.hard_failure) == (StepOutcome.PASSED, None, None)
    assert result.details["passed"] is True
    assert result.details["stages"][0]["stage"] == "stage_0"


async def test_a_failed_stage_is_a_hard_failure_with_its_reason(settings: Settings) -> None:
    rule = ContentModerationRule(
        _moderation(
            StageVerdict.ok("fine"),
            StageVerdict.fail(RejectionReason.NOT_NATURE, "not a nature subject"),
        )
    )

    result = await rule.evaluate(rule_context(settings.verification), unused_session())

    assert (result.outcome, result.score) == (StepOutcome.FAILED, None)
    assert result.hard_failure is RejectionReason.NOT_NATURE
    assert result.explanation == "not a nature subject"
    assert result.details["failed_stage"] == "stage_1"


# --- Duplicate check ------------------------------------------------------------------------

EARLY = datetime(2026, 4, 1, tzinfo=UTC)
NOW = datetime(2026, 4, 10, tzinfo=UTC)
LATE = datetime(2026, 4, 20, tzinfo=UTC)


def _match(purpose: MediaPurpose = MediaPurpose.OBSERVATION, **values: Any) -> DuplicateMatch:
    defaults: dict[str, Any] = {
        "media_id": uuid.uuid4(),
        "kind": DuplicateKind.NEAR,
        "phash_distance": 2,
        "dhash_distance": 3,
        "similarity": 0.991234567,
        "purpose": purpose,
    }
    return DuplicateMatch(**{**defaults, **values})


def _duplicate_rule(
    monkeypatch: pytest.MonkeyPatch,
    matches: list[DuplicateMatch],
    owners: dict[uuid.UUID, MediaObservation],
) -> tuple[DuplicateCheckRule, list[Collection[uuid.UUID]]]:
    async def find(*args: Any, **kwargs: Any) -> list[DuplicateMatch]:
        return matches

    looked_up: list[Collection[uuid.UUID]] = []

    async def lookup(
        session: AsyncSession, media_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, MediaObservation]:
        looked_up.append(set(media_ids))
        return {media_id: owners[media_id] for media_id in media_ids if media_id in owners}

    monkeypatch.setattr(builtin_rules, "find_duplicates", find)
    return DuplicateCheckRule(lookup=lookup), looked_up


def _owner(
    media_id: uuid.UUID,
    created_at: datetime,
    *,
    deleted: bool = False,
    status: ObservationStatus = ObservationStatus.VERIFIED,
) -> MediaObservation:
    return MediaObservation(uuid.uuid4(), media_id, created_at, deleted, status)


def _current(ctx: Any, created_at: datetime = NOW) -> MediaObservation:
    """The observation being verified (claimed: ``processing``)."""
    return MediaObservation(
        ctx.observation_id, ctx.media.media_id, created_at, False, ObservationStatus.PROCESSING
    )


async def test_without_matches_the_duplicate_check_passes(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    rule, looked_up = _duplicate_rule(monkeypatch, [], {})

    result = await rule.evaluate(rule_context(settings.verification), unused_session())

    assert (result.outcome, result.hard_failure) == (StepOutcome.PASSED, None)
    assert result.details == {"matches": [], DUPLICATE_OF_KEY: None}
    assert looked_up == []


async def test_only_earlier_live_observations_and_references_count(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = rule_context(settings.verification)
    current = _current(ctx)
    earliest, earlier, later, deleted, unattached = (_match() for _ in range(5))
    reference = _match(MediaPurpose.SPECIES_REFERENCE, kind=DuplicateKind.EXACT)
    other_purpose = _match(MediaPurpose.POST)
    owners = {
        ctx.media.media_id: current,
        earliest.media_id: _owner(earliest.media_id, EARLY),
        earlier.media_id: _owner(earlier.media_id, datetime(2026, 4, 5, tzinfo=UTC)),
        later.media_id: _owner(later.media_id, LATE, status=ObservationStatus.REJECTED),
        deleted.media_id: _owner(deleted.media_id, EARLY, deleted=True),
    }
    matches = [reference, later, earlier, deleted, unattached, other_purpose, earliest]
    rule, looked_up = _duplicate_rule(monkeypatch, matches, owners)

    result = await rule.evaluate(ctx, unused_session())

    assert (result.outcome, result.score) == (StepOutcome.FAILED, None)
    assert result.hard_failure is RejectionReason.DUPLICATE
    assert result.details[DUPLICATE_OF_KEY] == str(owners[earliest.media_id].observation_id)
    verdicts = [(entry["counted"], entry["ignored_reason"]) for entry in result.details["matches"]]
    assert verdicts == [
        (True, None),
        (False, "later"),
        (True, None),
        (False, "deleted"),
        (False, "no_observation"),
        (False, "purpose"),
        (True, None),
    ]
    first = result.details["matches"][0]
    assert first == {
        "media_id": str(reference.media_id),
        "kind": "exact",
        "purpose": "species_reference",
        "phash_distance": 2,
        "dhash_distance": 3,
        "similarity": 0.9912,
        "observation_id": None,
        "observation_status": None,
        "counted": True,
        "conflict": False,
        "ignored_reason": None,
    }
    assert result.details["matches"][1]["observation_status"] == "rejected"
    assert looked_up == [{ctx.media.media_id, *(match.media_id for match in matches)}]


async def test_ignored_matches_alone_pass_and_are_recorded(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = rule_context(settings.verification)
    later = _match(similarity=None)
    owners = {
        ctx.media.media_id: _current(ctx),
        later.media_id: _owner(later.media_id, LATE, status=ObservationStatus.REJECTED),
    }
    rule, _ = _duplicate_rule(monkeypatch, [later], owners)

    result = await rule.evaluate(ctx, unused_session())

    assert (result.outcome, result.hard_failure) == (StepOutcome.PASSED, None)
    assert result.details["matches"][0]["similarity"] is None
    assert result.details["matches"][0]["ignored_reason"] == "later"


async def test_equal_creation_times_are_ordered_by_observation_id(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = rule_context(settings.verification, observation_id=uuid.UUID(int=5))
    smaller, larger = _match(), _match()
    rejected = ObservationStatus.REJECTED
    owners = {
        ctx.media.media_id: _current(ctx),
        smaller.media_id: MediaObservation(
            uuid.UUID(int=4), smaller.media_id, NOW, False, rejected
        ),
        larger.media_id: MediaObservation(uuid.UUID(int=6), larger.media_id, NOW, False, rejected),
    }
    rule, _ = _duplicate_rule(monkeypatch, [larger, smaller], owners)

    result = await rule.evaluate(ctx, unused_session())

    assert [entry["counted"] for entry in result.details["matches"]] == [False, True]
    assert result.details[DUPLICATE_OF_KEY] == str(uuid.UUID(int=4))


@pytest.mark.parametrize("status", [ObservationStatus.VERIFIED, ObservationStatus.EXPERT_REVIEW])
async def test_a_later_copy_that_was_already_accepted_sends_the_photo_to_experts(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, status: ObservationStatus
) -> None:
    # The later copy was checked before this photo was processed (a delayed
    # or retried attempt): it could not see this one and passed.
    ctx = rule_context(settings.verification)
    later = _match(kind=DuplicateKind.EXACT)
    owner = _owner(later.media_id, LATE, status=status)
    rule, _ = _duplicate_rule(
        monkeypatch, [later], {ctx.media.media_id: _current(ctx), later.media_id: owner}
    )

    result = await rule.evaluate(ctx, unused_session())

    assert (result.outcome, result.score, result.hard_failure) == (
        StepOutcome.INCONCLUSIVE,
        None,
        None,
    )
    assert result.review_reasons == (REASON_DUPLICATE_CONFLICT,) == ("duplicate_conflict",)
    (entry,) = result.details["matches"]
    assert entry["observation_id"] == str(owner.observation_id)
    assert entry["observation_status"] == status.value
    assert (entry["counted"], entry["conflict"], entry["ignored_reason"]) == (False, True, None)
    assert result.details[DUPLICATE_OF_KEY] is None


@pytest.mark.parametrize("status", [ObservationStatus.PENDING, ObservationStatus.PROCESSING])
async def test_a_later_copy_still_being_verified_makes_the_check_wait(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, status: ObservationStatus
) -> None:
    ctx = rule_context(settings.verification)
    later = _match()
    owners = {
        ctx.media.media_id: _current(ctx),
        later.media_id: _owner(later.media_id, LATE, status=status),
    }
    rule, _ = _duplicate_rule(monkeypatch, [later], owners)

    with pytest.raises(DuplicateCopyPendingError) as caught:
        await rule.evaluate(ctx, unused_session())

    # A transient condition: the pipeline retries the attempt (on_error=retry).
    assert isinstance(caught.value, RuleUnavailableError)
    assert rule.on_error is OnError.RETRY
    assert error_text(caught.value) == (
        "DuplicateCopyPendingError: a later observation with a copy of the photo is still "
        "being verified"
    )


async def test_an_earlier_copy_rejects_without_waiting_for_later_ones(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = rule_context(settings.verification)
    earlier, accepted, undecided = _match(), _match(), _match()
    owners = {
        ctx.media.media_id: _current(ctx),
        earlier.media_id: _owner(earlier.media_id, EARLY, status=ObservationStatus.VERIFIED),
        accepted.media_id: _owner(accepted.media_id, LATE, status=ObservationStatus.VERIFIED),
        undecided.media_id: _owner(undecided.media_id, LATE, status=ObservationStatus.PENDING),
    }
    rule, _ = _duplicate_rule(monkeypatch, [undecided, accepted, earlier], owners)

    result = await rule.evaluate(ctx, unused_session())

    assert result.hard_failure is RejectionReason.DUPLICATE
    assert result.review_reasons == ()
    assert result.details[DUPLICATE_OF_KEY] == str(owners[earlier.media_id].observation_id)


async def test_an_accepted_later_copy_needs_no_wait_for_undecided_ones(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = rule_context(settings.verification)
    accepted, undecided = _match(), _match()
    owners = {
        ctx.media.media_id: _current(ctx),
        accepted.media_id: _owner(accepted.media_id, LATE, status=ObservationStatus.EXPERT_REVIEW),
        undecided.media_id: _owner(undecided.media_id, LATE, status=ObservationStatus.PROCESSING),
    }
    rule, _ = _duplicate_rule(monkeypatch, [undecided, accepted], owners)

    result = await rule.evaluate(ctx, unused_session())

    assert result.outcome is StepOutcome.INCONCLUSIVE
    assert result.review_reasons == (REASON_DUPLICATE_CONFLICT,)
    assert [entry["conflict"] for entry in result.details["matches"]] == [False, True]


async def test_the_observation_must_own_its_media(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    rule, _ = _duplicate_rule(monkeypatch, [_match()], {})

    with pytest.raises(LookupError, match="not the owner of its media"):
        await rule.evaluate(rule_context(settings.verification), unused_session())


# --- Visual recognition ---------------------------------------------------------------------


def test_predictions_are_ranked_best_first_and_stably() -> None:
    a = Prediction(uuid.uuid4(), None, 0.4)
    b = Prediction(None, "Bellis perennis", 0.9)
    c = Prediction(None, "Crocus biflorus", 0.4)

    assert ranked([a, b, c]) == (b, a, c)


async def test_no_prediction_resolves_to_nothing_without_a_query() -> None:
    outcome = await resolve_top_prediction(unused_session(), [], min_confidence=0.3)

    assert (outcome.top, outcome.predicted, outcome.decided) == (None, None, None)


async def test_without_predictions_visual_recognition_is_inconclusive_with_score_zero(
    settings: Settings,
) -> None:
    rule = VisualRecognitionRule(ScriptedClassifier([]))

    result = await rule.evaluate(rule_context(settings.verification), unused_session())

    assert (result.outcome, result.score, result.predictions) == (
        StepOutcome.INCONCLUSIVE,
        0.0,
        (),
    )
    assert result.details == {
        "classifier": "scripted",
        "classifier_version": "1",
        "top_k": 5,
        "min_confidence": settings.verification.min_prediction_confidence,
        "predictions": [],
        "predicted_species_id": None,
        "decided_species_id": None,
    }


async def test_the_classifier_gets_the_hints_and_its_output_is_checked(
    settings: Settings,
) -> None:
    classifier = ScriptedClassifier([{"species": "not a Prediction"}])  # type: ignore[list-item]
    ctx = rule_context(settings.verification)

    with pytest.raises(TypeError, match="must return Prediction objects"):
        await VisualRecognitionRule(classifier, top_k=3).evaluate(ctx, unused_session())

    assert classifier.requests == [
        {
            "media_id": ctx.media.media_id,
            "category_code": ctx.category_code,
            "suggested_species_id": ctx.suggested_species_id,
            "top_k": 3,
        }
    ]


@pytest.mark.parametrize("top_k", [0, -1, True, 2.5])
def test_top_k_must_be_a_positive_integer(top_k: Any) -> None:
    with pytest.raises(ValueError, match="top_k"):
        VisualRecognitionRule(MockClassifier(confidence=0.9), top_k=top_k)


# --- Habitat match --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("inside", "distance_m", "in_season", "expected"),
    [
        (True, 0.0, None, 1.0),
        (True, 0.0, True, 1.0),
        (True, 0.0, False, 0.5),
        (False, 10_000.0, None, 0.8),
        (False, 25_000.0, True, 0.5),
        (False, 25_000.0, False, 0.25),
        (False, 50_000.0, None, 0.0),
        (False, 450_000.0, None, 0.0),
    ],
)
def test_the_habitat_score_decays_with_distance_and_halves_out_of_season(
    inside: bool, distance_m: float, in_season: bool | None, expected: float
) -> None:
    assert habitat_score(
        inside=inside, distance_m=distance_m, max_distance_km=50.0, in_season=in_season
    ) == pytest.approx(expected)


async def test_habitat_match_is_skipped_without_a_species(settings: Settings) -> None:
    result = await HabitatMatchRule().evaluate(
        rule_context(settings.verification), unused_session()
    )

    assert (result.outcome, result.score) == (StepOutcome.SKIPPED, None)
    assert result.details == {"reason": "no_species"}


async def test_habitat_match_is_skipped_for_a_species_without_a_range(settings: Settings) -> None:
    species = species_brief(has_habitat_range=False)
    ctx = rule_context(settings.verification, candidate_species=species)

    result = await HabitatMatchRule().evaluate(ctx, unused_session())

    assert result.outcome is StepOutcome.SKIPPED
    assert result.details == {"reason": "no_range", "species_id": str(species.id)}


# --- External reference ---------------------------------------------------------------------


async def test_external_reference_never_queries_a_source_for_a_hidden_location(
    settings: Settings,
) -> None:
    source = ScriptedExternalReference(ExternalReferenceResult.skip("x", "unused"))
    species = species_brief()
    ctx = rule_context(
        settings.verification,
        candidate_species=species,
        location_visibility=LocationVisibility.HIDDEN,
    )

    result = await ExternalReferenceRule(source).evaluate(ctx, unused_session())

    assert (result.outcome, result.score, result.hard_failure) == (StepOutcome.SKIPPED, None, None)
    assert result.details == {
        "reason": "hidden_location",
        "source": "scripted_reference",
        "species_id": str(species.id),
    }
    assert source.calls == 0
    assert source.cells == []


async def test_gbif_receives_no_request_for_a_hidden_observation(settings: Settings) -> None:
    # The stored cell of a hidden location exists (aggregation), but the user
    # asked that no region of it ever leave the system.
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"offset": 0, "limit": 0, "count": 3})

    gbif = GbifExternalReference(
        base_url="https://gbif.test/v1",
        timeout_seconds=3.0,
        transport=httpx.MockTransport(handler),
    )
    species = species_brief(external_refs={"gbif_key": 3033830})
    rule = ExternalReferenceRule(gbif)
    hidden = rule_context(
        settings.verification,
        candidate_species=species,
        location_visibility=LocationVisibility.HIDDEN,
    )

    result = await rule.evaluate(hidden, unused_session())

    assert result.outcome is StepOutcome.SKIPPED
    assert result.details["reason"] == "hidden_location"
    assert requests == []
    # A generalised location of the same observation is still cross-checked.
    generalized = dataclasses.replace(hidden, location_visibility=LocationVisibility.GENERALIZED)
    assert (await rule.evaluate(generalized, unused_session())).outcome is StepOutcome.PASSED
    assert len(requests) == 1


async def test_external_reference_is_skipped_without_a_species(settings: Settings) -> None:
    source = ScriptedExternalReference(ExternalReferenceResult.skip("x", "unused"))

    result = await ExternalReferenceRule(source).evaluate(
        rule_context(settings.verification), unused_session()
    )

    assert result.outcome is StepOutcome.SKIPPED
    assert result.details == {"reason": "no_species", "source": "scripted_reference"}
    assert source.calls == 0


@pytest.mark.parametrize(
    ("source", "outcome", "score"),
    [
        (MockExternalReference(), StepOutcome.PASSED, 1.0),
        (DisabledExternalReference(), StepOutcome.SKIPPED, None),
    ],
    ids=["mock-matched", "disabled"],
)
async def test_external_reference_maps_the_source_result(
    settings: Settings, source: Any, outcome: StepOutcome, score: float | None
) -> None:
    species = species_brief()
    ctx = rule_context(settings.verification, candidate_species=species)

    result = await ExternalReferenceRule(source).evaluate(ctx, unused_session())

    assert (result.outcome, result.score) == (outcome, score)
    assert result.details["source"] == source.name
    assert result.details["source_version"] == source.version
    assert result.details["species_id"] == str(species.id)
    assert result.details["skipped"] is (outcome is StepOutcome.SKIPPED)


async def test_external_reference_is_inconclusive_without_confirmation(
    settings: Settings,
) -> None:
    source = ScriptedExternalReference(
        ExternalReferenceResult(
            matched=False, score=0.3, source="scripted_reference", details={"occurrences": 0}
        )
    )
    ctx = rule_context(settings.verification, candidate_species=species_brief())

    result = await ExternalReferenceRule(source).evaluate(ctx, unused_session())

    assert (result.outcome, result.score) == (StepOutcome.INCONCLUSIVE, 0.3)
    assert result.details["reference"] == {"occurrences": 0}
    assert result.details["matched"] is False
    # The source sees the stored cell, never coordinates.
    assert source.cells == [RAW_CELL]
