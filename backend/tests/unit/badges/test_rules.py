"""The badge rule engine: every built-in rule, parameter validation, the registry,
plugin loading and the skipping (and logging once) of unusable badges."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from app.core.config import BadgeSettings, Settings
from app.core.plugins import PluginLoadError
from app.modules.badges import rules
from app.modules.badges.catalogue import DEFAULT_BADGES
from app.modules.badges.rules import (
    BADGE_TRIGGERS,
    CONTEST_FINALIZED,
    OBSERVATION_VERIFIED,
    ONE_OFF,
    AwardDecision,
    BadgeFacts,
    BadgeRuleRegistry,
    CandidateBadge,
    ContestPrizeRule,
    ContestResult,
    ContestWinnerParams,
    ContestWinnerRule,
    ContestWinsCountRule,
    DiscoveryStats,
    EarnedBadge,
    EndemicSpeciesCountRule,
    InvalidRuleParamsError,
    NoParams,
    RepeatableOnlyRuleError,
    RuleRegistrationError,
    ThresholdParams,
    UniqueSpeciesCountRule,
    UniqueSpeciesParams,
    UnknownRuleTypeError,
    VerifiedObservationCountRule,
    build_rule_registry,
    builtin_rules,
    default_rule_registry,
)
from tests.logs import capture_module_logs
from tests.unit.badges import rule_plugins

PLUGINS = "tests.unit.badges.rule_plugins"
USER = uuid.UUID("0193b7c4-0000-7000-8000-0000000000aa")
CONTEST = uuid.UUID("0193b7c4-0000-7000-8000-0000000000cc")
BUILTIN_TYPES = (
    "unique_species_count",
    "endemic_species_count",
    "verified_observation_count",
    "contest_winner",
    "contest_wins_count",
    "contest_prize",
)


def _stats(
    *,
    unique: int = 0,
    by_category: Mapping[str, int] | None = None,
    endemic: int = 0,
    observations: int = 0,
) -> DiscoveryStats:
    return DiscoveryStats(
        unique_species=unique,
        unique_species_by_category=by_category or {},
        endemic_species=endemic,
        verified_observations=observations,
    )


def _observation_facts(stats: DiscoveryStats, *, wins: int = 0) -> BadgeFacts:
    return BadgeFacts(user_id=USER, stats=stats, contest=None, contest_wins=wins)


def _contest_facts(*, rank: int, is_winner: bool = True, wins: int = 1) -> BadgeFacts:
    return BadgeFacts(
        user_id=USER,
        stats=None,
        contest=ContestResult(contest_id=CONTEST, rank=rank, is_winner=is_winner),
        contest_wins=wins,
    )


def _candidate(
    rule_type: str,
    params: Mapping[str, Any],
    *,
    code: str | None = None,
    repeatable: bool = False,
    badge_id: uuid.UUID | None = None,
) -> CandidateBadge:
    return CandidateBadge(
        id=badge_id or uuid.uuid4(),
        code=code or f"badge_{uuid.uuid4().hex[:8]}",
        rule_type=rule_type,
        rule_params=params,
        is_repeatable=repeatable,
    )


# --- Built-in rules ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("unique", "threshold", "awarded"),
    [(0, 1, False), (1, 1, True), (9, 10, False), (10, 10, True), (51, 50, True)],
)
def test_unique_species_count_awards_once_the_threshold_is_reached(
    unique: int, threshold: int, awarded: bool
) -> None:
    rule = UniqueSpeciesCountRule()
    params = UniqueSpeciesParams(threshold=threshold)

    decisions = rule.evaluate(params, _observation_facts(_stats(unique=unique)), repeatable=False)

    assert decisions == ([ONE_OFF] if awarded else [])


def test_category_expertise_counts_only_the_category() -> None:
    rule = UniqueSpeciesCountRule()
    params = UniqueSpeciesParams(threshold=10, category_code="flower")
    nine_flowers = _stats(unique=30, by_category={"flower": 9, "tree": 21})
    ten_flowers = _stats(unique=11, by_category={"flower": 10, "tree": 1})
    no_flowers = _stats(unique=40, by_category={"tree": 40})

    assert rule.evaluate(params, _observation_facts(nine_flowers), repeatable=False) == []
    assert rule.evaluate(params, _observation_facts(ten_flowers), repeatable=False) == [ONE_OFF]
    assert rule.evaluate(params, _observation_facts(no_flowers), repeatable=False) == []


def test_endemic_and_observation_counts() -> None:
    endemic = EndemicSpeciesCountRule()
    observations = VerifiedObservationCountRule()
    stats = _stats(unique=3, endemic=1, observations=7)

    assert endemic.evaluate(
        ThresholdParams(threshold=1), _observation_facts(stats), repeatable=False
    ) == [ONE_OFF]
    assert (
        endemic.evaluate(ThresholdParams(threshold=2), _observation_facts(stats), repeatable=False)
        == []
    )
    assert observations.evaluate(
        ThresholdParams(threshold=7), _observation_facts(stats), repeatable=False
    ) == [ONE_OFF]
    assert (
        observations.evaluate(
            ThresholdParams(threshold=8), _observation_facts(stats), repeatable=False
        )
        == []
    )


@pytest.mark.parametrize(
    "rule",
    [UniqueSpeciesCountRule(), EndemicSpeciesCountRule(), VerifiedObservationCountRule()],
)
def test_observation_rules_need_discovery_statistics(rule: Any) -> None:
    params = rule.params_model(threshold=1)

    assert rule.evaluate(params, _contest_facts(rank=1), repeatable=False) == []


def test_count_milestones_are_awarded_once_even_for_repeatable_badges() -> None:
    rule = UniqueSpeciesCountRule()
    params = UniqueSpeciesParams(threshold=10)

    decisions = rule.evaluate(params, _observation_facts(_stats(unique=35)), repeatable=True)

    assert decisions == [AwardDecision(context_key="", contest_id=None)]


@pytest.mark.parametrize(
    ("rank", "max_rank", "awarded"), [(1, 1, True), (2, 1, False), (3, 3, True), (4, 3, False)]
)
def test_contest_winner_awards_once_per_contest_up_to_the_rank(
    rank: int, max_rank: int, awarded: bool
) -> None:
    rule = ContestWinnerRule()

    decisions = rule.evaluate(
        ContestWinnerParams(max_rank=max_rank), _contest_facts(rank=rank), repeatable=True
    )

    expected = [AwardDecision(context_key=str(CONTEST), contest_id=CONTEST)]
    assert decisions == (expected if awarded else [])


def test_contest_winner_needs_a_winner_a_contest_and_a_repeatable_badge() -> None:
    rule = ContestWinnerRule()
    params = ContestWinnerParams(max_rank=3)

    assert rule.evaluate(params, _contest_facts(rank=1), repeatable=False) == []
    assert rule.evaluate(params, _contest_facts(rank=1, is_winner=False), repeatable=True) == []
    assert rule.evaluate(params, _observation_facts(_stats(unique=5)), repeatable=True) == []
    assert ContestWinnerRule.repeatable_only is True


def test_contest_wins_count_is_a_career_milestone() -> None:
    rule = ContestWinsCountRule()
    params = ThresholdParams(threshold=3)

    assert rule.evaluate(params, _contest_facts(rank=2, wins=2), repeatable=False) == []
    assert rule.evaluate(params, _contest_facts(rank=2, wins=3), repeatable=False) == [ONE_OFF]
    assert rule.evaluate(params, _contest_facts(rank=2, wins=5), repeatable=True) == [ONE_OFF]


def test_contest_prize_badges_are_never_awarded_by_a_rule() -> None:
    rule = ContestPrizeRule()

    assert rule.evaluate(NoParams(), _contest_facts(rank=1, wins=9), repeatable=True) == []
    assert rule.evaluate(NoParams(), _contest_facts(rank=1, wins=9), repeatable=False) == []


def test_a_rule_refuses_parameters_of_another_model() -> None:
    with pytest.raises(TypeError, match="UniqueSpeciesParams"):
        UniqueSpeciesCountRule().evaluate(
            ContestWinnerParams(max_rank=1), _observation_facts(_stats()), repeatable=False
        )


def test_builtin_triggers() -> None:
    triggers = {rule.rule_type: rule.triggers for rule in builtin_rules()}

    assert triggers == {
        "unique_species_count": frozenset({OBSERVATION_VERIFIED}),
        "endemic_species_count": frozenset({OBSERVATION_VERIFIED}),
        "verified_observation_count": frozenset({OBSERVATION_VERIFIED}),
        "contest_winner": frozenset({CONTEST_FINALIZED}),
        "contest_wins_count": frozenset({CONTEST_FINALIZED}),
        "contest_prize": frozenset({CONTEST_FINALIZED}),
    }
    assert frozenset({"observation.verified", "contest.finalized"}) == BADGE_TRIGGERS


# --- Parameters -------------------------------------------------------------------------------


def test_the_default_catalogue_validates_against_the_builtin_rules() -> None:
    registry = BadgeRuleRegistry(builtin_rules())

    for badge in DEFAULT_BADGES:
        params = registry.validate_definition(
            badge.rule_type, badge.rule_params, repeatable=badge.is_repeatable
        )
        assert params.model_dump(exclude_unset=True) == dict(badge.rule_params)


@pytest.mark.parametrize(
    ("rule_type", "raw", "problem"),
    [
        ("unique_species_count", {}, "threshold: missing"),
        ("unique_species_count", {"threshold": 0}, "threshold: greater_than_equal"),
        ("unique_species_count", {"threshold": "10"}, "threshold: int_type"),
        ("unique_species_count", {"threshold": True}, "threshold: int_type"),
        ("unique_species_count", {"threshold": 1.5}, "threshold: int_type"),
        ("unique_species_count", {"threshold": 2_000_000}, "threshold: less_than_equal"),
        (
            "unique_species_count",
            {"threshold": 1, "category_code": "Flower!"},
            "category_code: string_pattern_mismatch",
        ),
        ("unique_species_count", {"threshold": 1, "extra": 1}, "extra: extra_forbidden"),
        ("endemic_species_count", {"threshold": -1}, "threshold: greater_than_equal"),
        ("contest_winner", {"max_rank": 0}, "max_rank: greater_than_equal"),
        ("contest_prize", {"threshold": 1}, "threshold: extra_forbidden"),
    ],
)
def test_invalid_parameters_name_the_field_never_the_value(
    rule_type: str, raw: dict[str, Any], problem: str
) -> None:
    registry = BadgeRuleRegistry(builtin_rules())

    with pytest.raises(InvalidRuleParamsError) as caught:
        registry.validate_params(rule_type, raw)

    assert problem in caught.value.problems
    rendered = " ".join([str(caught.value), *caught.value.problems])
    assert "Flower!" not in rendered
    assert "2000000" not in rendered


def test_parameters_must_be_an_object() -> None:
    registry = BadgeRuleRegistry(builtin_rules())

    with pytest.raises(InvalidRuleParamsError) as caught:
        registry.validate_params("unique_species_count", [1, 2])

    assert caught.value.problems == ("params: object_type",)


def test_unknown_rule_types_and_repeatable_only_rules() -> None:
    registry = BadgeRuleRegistry(builtin_rules())

    with pytest.raises(UnknownRuleTypeError):
        registry.get("photo_count")
    with pytest.raises(UnknownRuleTypeError):
        registry.validate_params("photo_count", {})
    with pytest.raises(RepeatableOnlyRuleError) as caught:
        registry.validate_definition("contest_winner", {"max_rank": 1}, repeatable=False)
    assert caught.value.problems == ("is_repeatable: repeatable_required",)
    params = registry.validate_definition("contest_winner", {"max_rank": 1}, repeatable=True)
    assert params == ContestWinnerParams(max_rank=1)


# --- Registry ---------------------------------------------------------------------------------


def test_the_registry_holds_the_builtin_rules_in_order(settings: Settings) -> None:
    registry = build_rule_registry(settings)

    assert registry.rule_types() == BUILTIN_TYPES
    assert len(registry) == len(BUILTIN_TYPES)
    assert "contest_winner" in registry
    assert "photo_count" not in registry
    assert isinstance(registry.get("contest_prize"), ContestPrizeRule)


def test_a_rule_type_is_registered_once() -> None:
    registry = BadgeRuleRegistry(builtin_rules())

    with pytest.raises(RuleRegistrationError, match="already registered"):
        registry.register(UniqueSpeciesCountRule())


class _Params(BaseModel):
    pass


def _rule_class(**attributes: Any) -> type:
    base: dict[str, Any] = {
        "rule_type": "valid_rule",
        "triggers": frozenset({OBSERVATION_VERIFIED}),
        "params_model": _Params,
        "evaluate": lambda self, params, facts, *, repeatable: [],
    }
    base.update(attributes)
    return type("CustomRule", (), base)


@pytest.mark.parametrize(
    ("attributes", "message"),
    [
        ({"rule_type": "Bad-Type"}, "snake_case 'rule_type'"),
        ({"rule_type": "x" * 65}, "snake_case 'rule_type'"),
        ({"rule_type": None}, "snake_case 'rule_type'"),
        ({"triggers": frozenset()}, "non-empty frozenset"),
        ({"triggers": {OBSERVATION_VERIFIED}}, "non-empty frozenset"),
        ({"triggers": frozenset({"observation.deleted"})}, "non-empty frozenset"),
        ({"params_model": dict}, "pydantic 'params_model'"),
        ({"params_model": _Params()}, "pydantic 'params_model'"),
        ({"evaluate": None}, "plain \\(not async\\) 'evaluate'"),
        ({"repeatable_only": "yes"}, "'repeatable_only' must be a bool"),
    ],
)
def test_malformed_rules_are_refused(attributes: dict[str, Any], message: str) -> None:
    registry = BadgeRuleRegistry()

    with pytest.raises(RuleRegistrationError, match=message):
        registry.register(_rule_class(**attributes)())

    assert len(registry) == 0


def test_a_well_formed_custom_rule_is_accepted() -> None:
    registry = BadgeRuleRegistry()

    rule = registry.register(_rule_class(repeatable_only=False)())

    assert registry.get("valid_rule") is rule


# --- Plugins ----------------------------------------------------------------------------------


def _with_plugins(settings: Settings, *plugins: str) -> Settings:
    return settings.model_copy(update={"badges": BadgeSettings(rule_plugins=list(plugins))})


def test_plugins_add_rules_after_the_builtins(settings: Settings) -> None:
    registry = build_rule_registry(
        _with_plugins(settings, f"{PLUGINS}:SpeciesInCategoriesRule", f"{PLUGINS}:ConfiguredRule")
    )

    assert registry.rule_types() == (*BUILTIN_TYPES, "species_in_categories", "configured")
    configured = registry.get("configured")
    assert isinstance(configured, rule_plugins.ConfiguredRule)
    assert configured.winners_count == settings.contests.winners_count


def test_rule_types_a_contest_result_never_triggers(settings: Settings) -> None:
    registry = build_rule_registry(
        _with_plugins(settings, f"{PLUGINS}:SpeciesInCategoriesRule", f"{PLUGINS}:ConfiguredRule")
    )

    assert registry.rule_types_not_triggered_by(CONTEST_FINALIZED) == {
        "unique_species_count",
        "endemic_species_count",
        "verified_observation_count",
        "species_in_categories",
    }
    assert registry.rule_types_not_triggered_by(OBSERVATION_VERIFIED) == {
        "contest_winner",
        "contest_wins_count",
        "contest_prize",
        "configured",
    }


def test_a_plugin_rule_is_evaluated_like_a_builtin(settings: Settings) -> None:
    registry = build_rule_registry(_with_plugins(settings, f"{PLUGINS}:SpeciesInCategoriesRule"))
    badge = _candidate("species_in_categories", {"categories": 2}, code="all_rounder")
    two = _stats(unique=3, by_category={"flower": 2, "tree": 1, "rock": 0})
    one = _stats(unique=3, by_category={"flower": 3, "rock": 0})

    assert registry.evaluate([badge], _observation_facts(two), event_type=OBSERVATION_VERIFIED) == [
        EarnedBadge(badge_id=badge.id, badge_code="all_rounder", context_key="", contest_id=None)
    ]
    assert (
        registry.evaluate([badge], _observation_facts(one), event_type=OBSERVATION_VERIFIED) == []
    )


@pytest.mark.parametrize(
    ("path", "message"),
    [
        (f"{PLUGINS}:DuplicateTypeRule", "already registered"),
        (f"{PLUGINS}:ForeignTriggerRule", "non-empty frozenset"),
        (f"{PLUGINS}:AsyncRule", "plain \\(not async\\) 'evaluate'"),
        (f"{PLUGINS}:NotARule", "snake_case 'rule_type'"),
        (f"{PLUGINS}:Missing", "does not exist"),
        ("tests.unit.badges.no_such_module:Rule", "cannot import module"),
    ],
)
def test_unusable_plugins_fail_the_registry_build(
    settings: Settings, path: str, message: str
) -> None:
    with pytest.raises(PluginLoadError, match=message):
        build_rule_registry(_with_plugins(settings, path))


def test_the_default_registry_is_built_once_from_the_process_settings() -> None:
    registry = default_rule_registry()

    assert default_rule_registry() is registry
    assert registry.rule_types()[: len(BUILTIN_TYPES)] == BUILTIN_TYPES


# --- Evaluation -------------------------------------------------------------------------------


def test_evaluation_selects_the_rules_the_event_triggers() -> None:
    registry = BadgeRuleRegistry(builtin_rules())
    first = _candidate("unique_species_count", {"threshold": 1}, code="first")
    champion = _candidate("contest_winner", {"max_rank": 1}, code="champion", repeatable=True)
    wins = _candidate("contest_wins_count", {"threshold": 1}, code="wins")

    verified = registry.evaluate(
        [first, champion, wins],
        BadgeFacts(user_id=USER, stats=_stats(unique=1), contest=None, contest_wins=4),
        event_type=OBSERVATION_VERIFIED,
    )
    finalized = registry.evaluate(
        [first, champion, wins], _contest_facts(rank=1, wins=1), event_type=CONTEST_FINALIZED
    )

    assert [earned.badge_code for earned in verified] == ["first"]
    assert finalized == [
        EarnedBadge(
            badge_id=champion.id,
            badge_code="champion",
            context_key=str(CONTEST),
            contest_id=CONTEST,
        ),
        EarnedBadge(badge_id=wins.id, badge_code="wins", context_key="", contest_id=None),
    ]
    assert registry.triggered([first, champion, wins], CONTEST_FINALIZED) == [champion, wins]


def test_unusable_badges_are_skipped_and_logged_once() -> None:
    registry = BadgeRuleRegistry(builtin_rules())
    good = _candidate("unique_species_count", {"threshold": 1}, code="good")
    unknown = _candidate("photo_count", {"threshold": 1}, code="unknown")
    invalid = _candidate("unique_species_count", {"threshold": "one"}, code="invalid")
    facts = _observation_facts(_stats(unique=1))

    with capture_module_logs(rules) as logs:
        first = registry.evaluate([unknown, invalid, good], facts, event_type=OBSERVATION_VERIFIED)
        second = registry.evaluate([unknown, invalid, good], facts, event_type=OBSERVATION_VERIFIED)

    assert [earned.badge_code for earned in first] == ["good"]
    assert [earned.badge_code for earned in second] == ["good"]
    assert logs == [
        {
            "event": "badge_skipped",
            "badge_id": str(unknown.id),
            "badge_code": "unknown",
            "rule_type": "photo_count",
            "reason": "unknown_rule_type",
            "log_level": "warning",
        },
        {
            "event": "badge_skipped",
            "badge_id": str(invalid.id),
            "badge_code": "invalid",
            "rule_type": "unique_species_count",
            "reason": "invalid_params",
            "log_level": "warning",
        },
    ]


def test_a_changed_definition_is_reported_again() -> None:
    registry = BadgeRuleRegistry(builtin_rules())
    badge_id = uuid.uuid4()
    before = _candidate("unique_species_count", {"threshold": 0}, badge_id=badge_id)
    after = _candidate("unique_species_count", {"threshold": -1}, badge_id=badge_id)
    facts = _observation_facts(_stats(unique=1))

    with capture_module_logs(rules) as logs:
        registry.evaluate([before], facts, event_type=OBSERVATION_VERIFIED)
        registry.evaluate([before], facts, event_type=OBSERVATION_VERIFIED)
        registry.evaluate([after], facts, event_type=OBSERVATION_VERIFIED)

    assert [entry["reason"] for entry in logs] == ["invalid_params", "invalid_params"]


class _ExplodingRule:
    rule_type: ClassVar[str] = "exploding"
    triggers: ClassVar[frozenset[str]] = frozenset({OBSERVATION_VERIFIED})
    params_model: ClassVar[type[BaseModel]] = NoParams

    def evaluate(
        self, params: BaseModel, facts: BadgeFacts, *, repeatable: bool
    ) -> list[AwardDecision]:
        msg = "secret detail 41.0151"
        raise RuntimeError(msg)


class _SloppyRule:
    rule_type: ClassVar[str] = "sloppy"
    triggers: ClassVar[frozenset[str]] = frozenset({OBSERVATION_VERIFIED})
    params_model: ClassVar[type[BaseModel]] = NoParams

    def __init__(self, decisions: object) -> None:
        self.decisions = decisions

    def evaluate(self, params: BaseModel, facts: BadgeFacts, *, repeatable: bool) -> Any:
        return self.decisions


def test_a_failing_rule_never_stops_the_other_badges() -> None:
    registry = BadgeRuleRegistry([*builtin_rules(), _ExplodingRule()])
    exploding = _candidate("exploding", {}, code="exploding")
    good = _candidate("unique_species_count", {"threshold": 1}, code="good")

    with capture_module_logs(rules) as logs:
        earned = registry.evaluate(
            [exploding, good], _observation_facts(_stats(unique=1)), event_type=OBSERVATION_VERIFIED
        )

    assert [item.badge_code for item in earned] == ["good"]
    (entry,) = logs
    assert entry["reason"] == "rule_failed"
    assert entry["error_type"] == "RuntimeError"
    assert "41.0151" not in repr(logs)


@pytest.mark.parametrize(
    "decisions",
    [
        None,
        (ONE_OFF,),
        [ONE_OFF, "award"],
        [AwardDecision(context_key="x" * 129, contest_id=None)],
        [AwardDecision(context_key="ok", contest_id="not-a-uuid")],  # type: ignore[arg-type]
    ],
)
def test_malformed_decisions_skip_the_badge(decisions: object) -> None:
    registry = BadgeRuleRegistry([_SloppyRule(decisions)])
    badge = _candidate("sloppy", {}, code="sloppy")

    with capture_module_logs(rules) as logs:
        earned = registry.evaluate(
            [badge], _observation_facts(_stats()), event_type=OBSERVATION_VERIFIED
        )

    assert earned == []
    assert [entry["reason"] for entry in logs] == ["invalid_decisions"]


def test_each_award_is_earned_once_per_context() -> None:
    registry = BadgeRuleRegistry(
        [_SloppyRule([ONE_OFF, ONE_OFF, AwardDecision(context_key="2026", contest_id=None)])]
    )
    badge = _candidate("sloppy", {}, code="sloppy", repeatable=True)

    earned = registry.evaluate(
        [badge], _observation_facts(_stats()), event_type=OBSERVATION_VERIFIED
    )

    assert [item.context_key for item in earned] == ["", "2026"]
