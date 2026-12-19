"""Badge rule engine (FOG-8): the strategies that decide which badges a user earned.

A ``badges`` row names a strategy (``rule_type``) and configures it
(``rule_params``), so a new badge or threshold is data, not code. A strategy
is a :class:`BadgeRule`: it declares the domain events that can satisfy it
(``triggers``), a pydantic model of its parameters (``params_model``) and a
pure ``evaluate`` over :class:`BadgeFacts` returning the awards the facts
justify (:class:`AwardDecision`). Evaluation does no I/O: the badges
consumer (:mod:`app.modules.badges.consumers`) loads the facts once per
event and asks the registry to evaluate every active badge whose rule the
event triggers (:meth:`BadgeRuleRegistry.evaluate`).

Built-in rules
--------------
* ``unique_species_count`` (``threshold >= 1``, optional ``category_code``:
  category expertise) on ``observation.verified``;
* ``endemic_species_count`` (``threshold >= 1``) on ``observation.verified``;
* ``verified_observation_count`` (``threshold >= 1``) on
  ``observation.verified``;
* ``contest_winner`` (``max_rank >= 1``) on ``contest.finalized``;
* ``contest_wins_count`` (``threshold >= 1``) on ``contest.finalized``;
* ``contest_prize`` (no parameters) on ``contest.finalized``.

The count rules award a milestone once: context key ``''``, whatever the
badge's ``is_repeatable`` says. ``contest_winner`` awards once per contest
(context key = the contest id, ``contest_id`` set) and applies to repeatable
badges only (:attr:`ContestWinnerRule.repeatable_only`: the registry
refuses a one-off definition). ``contest_prize`` awards nothing by itself:
it is the rule type of a badge that exists only as a contest's
``prize_badge_id``, which the consumer awards to the contest's winners
directly; with any other rule type the badge would also be awarded by that
rule, in every contest or observation the rule matches.

Plugins
-------
Further rules are classes named by import path in ``badges.rule_plugins``
(``package.module:Name``), loaded through :mod:`app.core.plugins` by
:func:`build_rule_registry`: a new kind of badge needs no change to existing
code (Open/Closed). A plugin may declare ``repeatable_only: ClassVar[bool]``
like ``contest_winner``. A plugin that is not a :class:`BadgeRule`, whose
rule type is taken or whose triggers are not events the badges consumer
receives (:data:`BADGE_TRIGGERS`) is a :class:`~app.core.plugins.PluginLoadError`,
so a misconfigured worker stops at start-up.

Unusable badges
---------------
A badge whose rule type is not registered, whose ``rule_params`` do not
validate, or whose rule raises or returns something other than a list of
:class:`AwardDecision` is skipped and logged once per registry (the
process-wide :func:`default_rule_registry`: once per process, again only if
the badge's definition changes); the other badges are evaluated normally, so
bad catalogue data never crashes the consumer. Log lines name the badge, the
rule type, a fixed reason and, for a failing rule, the exception class only.
"""

from __future__ import annotations

import functools
import inspect
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar, Final, Protocol, TypeVar, cast

import structlog
from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError as PydanticValidationError

from app.core import jsoncodec
from app.core.config import Settings, get_settings
from app.core.plugins import PluginLoadError, instantiate_plugin
from app.events.events import ContestFinalized, ObservationVerified
from app.modules.badges.catalogue import (
    RULE_CONTEST_WINNER,
    RULE_ENDEMIC_SPECIES_COUNT,
    RULE_UNIQUE_SPECIES_COUNT,
)

logger = structlog.get_logger(__name__)

RULE_VERIFIED_OBSERVATION_COUNT: Final = "verified_observation_count"
RULE_CONTEST_WINS_COUNT: Final = "contest_wins_count"
RULE_CONTEST_PRIZE: Final = "contest_prize"

OBSERVATION_VERIFIED: Final = ObservationVerified.event_type
CONTEST_FINALIZED: Final = ContestFinalized.event_type
# The events the badges consumer receives: every rule's triggers are among them.
BADGE_TRIGGERS: Final = frozenset({OBSERVATION_VERIFIED, CONTEST_FINALIZED})

# Lengths of badges.rule_type and user_badges.context_key.
RULE_TYPE_MAX_LENGTH: Final = 64
CONTEXT_KEY_MAX_LENGTH: Final = 128
# Upper bounds of the built-in parameters (a typo of a few zeros is refused).
MAX_THRESHOLD: Final = 1_000_000
MAX_RANK: Final = 1000
CATEGORY_CODE_PATTERN: Final = r"^[a-z0-9_]{1,32}$"

_RULE_TYPE = re.compile(rf"[a-z][a-z0-9_]{{0,{RULE_TYPE_MAX_LENGTH - 1}}}")

# Fixed reasons of a skipped badge (log field ``reason``).
REASON_UNKNOWN_RULE_TYPE: Final = "unknown_rule_type"
REASON_INVALID_PARAMS: Final = "invalid_params"
REASON_RULE_FAILED: Final = "rule_failed"
REASON_INVALID_DECISIONS: Final = "invalid_decisions"


# --- Errors ----------------------------------------------------------------------------------


class RuleDefinitionError(ValueError):
    """A badge definition (rule type and parameters) cannot be used.

    ``problems`` lists what is wrong as ``"<field path>: <error type>"``
    strings, never the offending values.
    """

    def __init__(self, message: str, *, problems: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.problems: tuple[str, ...] = tuple(problems)


class UnknownRuleTypeError(RuleDefinitionError):
    """No rule of this type is registered."""


class InvalidRuleParamsError(RuleDefinitionError):
    """The parameters do not validate against the rule's ``params_model``."""


class RepeatableOnlyRuleError(RuleDefinitionError):
    """The rule awards once per context and needs a repeatable badge."""


class RuleRegistrationError(ValueError):
    """An object is not a usable :class:`BadgeRule`, or its rule type is taken."""


# --- Facts and decisions ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DiscoveryStats:
    """A user's verified, non-deleted discoveries at evaluation time."""

    unique_species: int
    unique_species_by_category: Mapping[str, int]
    endemic_species: int
    verified_observations: int


@dataclass(frozen=True, slots=True)
class ContestResult:
    """The user's final standing in the contest whose finalisation is evaluated."""

    contest_id: uuid.UUID
    rank: int
    is_winner: bool


@dataclass(frozen=True, slots=True)
class BadgeFacts:
    """What the rules may look at for one user and one event."""

    user_id: uuid.UUID
    # Loaded for observation triggers, None for contest triggers.
    stats: DiscoveryStats | None
    # Set for contest.finalized, None otherwise.
    contest: ContestResult | None
    # Finalised contests the user won (contests.service.count_wins).
    contest_wins: int


@dataclass(frozen=True, slots=True)
class AwardDecision:
    """One award a rule justifies: ``context_key`` is ``''`` for one-off badges."""

    context_key: str
    contest_id: uuid.UUID | None


ONE_OFF: Final = AwardDecision(context_key="", contest_id=None)


class BadgeRule(Protocol):
    """A badge strategy (see the module docstring)."""

    rule_type: ClassVar[str]
    # Event types that can satisfy the rule (a subset of BADGE_TRIGGERS).
    triggers: ClassVar[frozenset[str]]
    params_model: ClassVar[type[BaseModel]]

    def evaluate(
        self, params: BaseModel, facts: BadgeFacts, *, repeatable: bool
    ) -> list[AwardDecision]: ...


# --- Built-in rules --------------------------------------------------------------------------


class RuleParams(BaseModel):
    """Base of rule parameter models: strict JSON types, unknown keys refused."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class ThresholdParams(RuleParams):
    threshold: int = Field(ge=1, le=MAX_THRESHOLD)


class UniqueSpeciesParams(ThresholdParams):
    # Category expertise: count only species of this category.
    category_code: str | None = Field(default=None, pattern=CATEGORY_CODE_PATTERN)


class ContestWinnerParams(RuleParams):
    max_rank: int = Field(ge=1, le=MAX_RANK)


class NoParams(RuleParams):
    """A rule without parameters (``{}``)."""


_P = TypeVar("_P", bound=BaseModel)


def _params_of(params: BaseModel, model: type[_P]) -> _P:
    if not isinstance(params, model):
        msg = f"expected {model.__name__} parameters, got {type(params).__name__}"
        raise TypeError(msg)
    return params


def _milestone(count: int, threshold: int) -> list[AwardDecision]:
    return [ONE_OFF] if count >= threshold else []


class UniqueSpeciesCountRule:
    """Distinct verified species, overall or of one category (category expertise)."""

    rule_type: ClassVar[str] = RULE_UNIQUE_SPECIES_COUNT
    triggers: ClassVar[frozenset[str]] = frozenset({OBSERVATION_VERIFIED})
    params_model: ClassVar[type[BaseModel]] = UniqueSpeciesParams

    def evaluate(
        self, params: BaseModel, facts: BadgeFacts, *, repeatable: bool
    ) -> list[AwardDecision]:
        checked = _params_of(params, UniqueSpeciesParams)
        if facts.stats is None:
            return []
        count = (
            facts.stats.unique_species
            if checked.category_code is None
            else facts.stats.unique_species_by_category.get(checked.category_code, 0)
        )
        return _milestone(count, checked.threshold)


class EndemicSpeciesCountRule:
    """Distinct verified endemic species."""

    rule_type: ClassVar[str] = RULE_ENDEMIC_SPECIES_COUNT
    triggers: ClassVar[frozenset[str]] = frozenset({OBSERVATION_VERIFIED})
    params_model: ClassVar[type[BaseModel]] = ThresholdParams

    def evaluate(
        self, params: BaseModel, facts: BadgeFacts, *, repeatable: bool
    ) -> list[AwardDecision]:
        checked = _params_of(params, ThresholdParams)
        if facts.stats is None:
            return []
        return _milestone(facts.stats.endemic_species, checked.threshold)


class VerifiedObservationCountRule:
    """Verified, non-deleted observations (every sighting counts)."""

    rule_type: ClassVar[str] = RULE_VERIFIED_OBSERVATION_COUNT
    triggers: ClassVar[frozenset[str]] = frozenset({OBSERVATION_VERIFIED})
    params_model: ClassVar[type[BaseModel]] = ThresholdParams

    def evaluate(
        self, params: BaseModel, facts: BadgeFacts, *, repeatable: bool
    ) -> list[AwardDecision]:
        checked = _params_of(params, ThresholdParams)
        if facts.stats is None:
            return []
        return _milestone(facts.stats.verified_observations, checked.threshold)


class ContestWinnerRule:
    """A winner ranked ``max_rank`` or better: one award per contest."""

    rule_type: ClassVar[str] = RULE_CONTEST_WINNER
    triggers: ClassVar[frozenset[str]] = frozenset({CONTEST_FINALIZED})
    params_model: ClassVar[type[BaseModel]] = ContestWinnerParams
    repeatable_only: ClassVar[bool] = True

    def evaluate(
        self, params: BaseModel, facts: BadgeFacts, *, repeatable: bool
    ) -> list[AwardDecision]:
        checked = _params_of(params, ContestWinnerParams)
        result = facts.contest
        if not repeatable or result is None or not result.is_winner:
            return []
        if result.rank > checked.max_rank:
            return []
        return [AwardDecision(context_key=str(result.contest_id), contest_id=result.contest_id)]


class ContestWinsCountRule:
    """Finalised contests won (a career milestone, awarded once)."""

    rule_type: ClassVar[str] = RULE_CONTEST_WINS_COUNT
    triggers: ClassVar[frozenset[str]] = frozenset({CONTEST_FINALIZED})
    params_model: ClassVar[type[BaseModel]] = ThresholdParams

    def evaluate(
        self, params: BaseModel, facts: BadgeFacts, *, repeatable: bool
    ) -> list[AwardDecision]:
        checked = _params_of(params, ThresholdParams)
        return _milestone(facts.contest_wins, checked.threshold)


class ContestPrizeRule:
    """A prize-only badge: awarded as a contest's ``prize_badge_id``, never by a rule."""

    rule_type: ClassVar[str] = RULE_CONTEST_PRIZE
    triggers: ClassVar[frozenset[str]] = frozenset({CONTEST_FINALIZED})
    params_model: ClassVar[type[BaseModel]] = NoParams

    def evaluate(
        self, params: BaseModel, facts: BadgeFacts, *, repeatable: bool
    ) -> list[AwardDecision]:
        _params_of(params, NoParams)
        return []


BUILTIN_RULE_CLASSES: Final[tuple[type[BadgeRule], ...]] = (
    UniqueSpeciesCountRule,
    EndemicSpeciesCountRule,
    VerifiedObservationCountRule,
    ContestWinnerRule,
    ContestWinsCountRule,
    ContestPrizeRule,
)


# --- Validation of rule objects --------------------------------------------------------------


def is_repeatable_only(rule: BadgeRule) -> bool:
    """Whether ``rule`` declares ``repeatable_only = True`` (optional attribute)."""
    return getattr(rule, "repeatable_only", False) is True


def validate_rule(rule: object) -> BadgeRule:
    """Return ``rule`` if it satisfies :class:`BadgeRule`; else :class:`RuleRegistrationError`."""
    kind = type(rule).__name__
    rule_type = getattr(rule, "rule_type", None)
    if not isinstance(rule_type, str) or not _RULE_TYPE.fullmatch(rule_type):
        msg = (
            f"badge rule {kind} needs a snake_case 'rule_type' of at most "
            f"{RULE_TYPE_MAX_LENGTH} characters"
        )
        raise RuleRegistrationError(msg)
    triggers = getattr(rule, "triggers", None)
    if (
        not isinstance(triggers, frozenset)
        or not triggers
        or not all(isinstance(trigger, str) for trigger in triggers)
        or not triggers <= BADGE_TRIGGERS
    ):
        msg = (
            f"badge rule {rule_type!r} needs 'triggers': a non-empty frozenset of "
            f"{sorted(BADGE_TRIGGERS)}"
        )
        raise RuleRegistrationError(msg)
    params_model = getattr(rule, "params_model", None)
    if not isinstance(params_model, type) or not issubclass(params_model, BaseModel):
        msg = f"badge rule {rule_type!r} needs a pydantic 'params_model'"
        raise RuleRegistrationError(msg)
    evaluate = getattr(rule, "evaluate", None)
    if not callable(evaluate) or inspect.iscoroutinefunction(evaluate):
        msg = f"badge rule {rule_type!r} needs a plain (not async) 'evaluate' method"
        raise RuleRegistrationError(msg)
    if not isinstance(getattr(rule, "repeatable_only", False), bool):
        msg = f"badge rule {rule_type!r}: 'repeatable_only' must be a bool"
        raise RuleRegistrationError(msg)
    return cast(BadgeRule, rule)


def _problems(error: PydanticValidationError) -> list[str]:
    """``"<path>: <type>"`` per validation error (pydantic's messages quote the input)."""
    problems = []
    for item in error.errors(include_url=False, include_input=False, include_context=False):
        path = ".".join(str(part) for part in item["loc"]) or "params"
        problems.append(f"{path}: {item['type']}")
    return problems


# --- Evaluation ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CandidateBadge:
    """An active catalogue entry the engine may award."""

    id: uuid.UUID
    code: str
    rule_type: str
    rule_params: Mapping[str, Any]
    is_repeatable: bool


@dataclass(frozen=True, slots=True)
class EarnedBadge:
    """An award the facts justify (inserted idempotently by the consumer)."""

    badge_id: uuid.UUID
    badge_code: str
    context_key: str
    contest_id: uuid.UUID | None


def _fingerprint(badge: CandidateBadge) -> bytes:
    """Identifies a badge's definition, so a changed definition is reported again."""
    try:
        params = jsoncodec.dumps(dict(badge.rule_params), sort_keys=True)
    except TypeError:
        params = repr(sorted(badge.rule_params.items(), key=repr)).encode()
    return badge.rule_type.encode() + b"\x00" + params


def _valid_decisions(decisions: object) -> list[AwardDecision] | None:
    if not isinstance(decisions, list):
        return None
    for decision in decisions:
        if (
            not isinstance(decision, AwardDecision)
            or not isinstance(decision.context_key, str)
            or len(decision.context_key) > CONTEXT_KEY_MAX_LENGTH
            or not (decision.contest_id is None or isinstance(decision.contest_id, uuid.UUID))
        ):
            return None
    return decisions


class BadgeRuleRegistry:
    """The rules by type, and the evaluation of catalogue entries against facts.

    ``register(rule)`` adds a rule (unique ``rule_type``); ``get`` and
    ``validate_params``/``validate_definition`` serve the admin endpoints;
    ``triggered`` and ``evaluate`` serve the consumer. The registry also
    remembers which unusable badges it already logged (module docstring).
    """

    def __init__(self, rules: Iterable[object] = ()) -> None:
        self._rules: dict[str, BadgeRule] = {}
        self._reported: set[tuple[uuid.UUID, str, bytes]] = set()
        for rule in rules:
            self.register(rule)

    def register(self, rule: object) -> BadgeRule:
        """Validate and add ``rule``; :class:`RuleRegistrationError` if invalid or taken."""
        validated = validate_rule(rule)
        if validated.rule_type in self._rules:
            msg = f"a badge rule of type {validated.rule_type!r} is already registered"
            raise RuleRegistrationError(msg)
        self._rules[validated.rule_type] = validated
        return validated

    def register_plugin(self, path: str, settings: Settings) -> BadgeRule:
        """Load the rule named by ``package.module:Name`` and register it.

        Every failure is a :class:`~app.core.plugins.PluginLoadError`.
        """
        rule = instantiate_plugin(path, settings)
        try:
            return self.register(rule)
        except RuleRegistrationError as exc:
            msg = f"{path!r} is not a usable badge rule: {exc}"
            raise PluginLoadError(msg) from exc

    def get(self, rule_type: str) -> BadgeRule:
        """The rule of ``rule_type``; :class:`UnknownRuleTypeError` if none is registered."""
        rule = self._rules.get(rule_type)
        if rule is None:
            msg = f"no badge rule of type {rule_type!r} is registered"
            raise UnknownRuleTypeError(msg)
        return rule

    def rule_types(self) -> tuple[str, ...]:
        """The registered rule types in registration order."""
        return tuple(self._rules)

    def rule_types_not_triggered_by(self, event_type: str) -> frozenset[str]:
        """The registered rule types whose triggers do not include ``event_type``.

        With ``contest.finalized``: the rules whose awards never stem from a
        contest result (award listings of users hidden from leaderboards).
        """
        return frozenset(
            rule_type for rule_type, rule in self._rules.items() if event_type not in rule.triggers
        )

    def __contains__(self, rule_type: object) -> bool:
        return rule_type in self._rules

    def __len__(self) -> int:
        return len(self._rules)

    def validate_params(self, rule_type: str, raw: object) -> BaseModel:
        """``raw`` parsed with the rule's ``params_model``.

        Raises :class:`UnknownRuleTypeError` or :class:`InvalidRuleParamsError`
        (its ``problems`` name the fields, never their values).
        """
        rule = self.get(rule_type)
        if not isinstance(raw, Mapping):
            msg = f"the parameters of rule type {rule_type!r} must be an object"
            raise InvalidRuleParamsError(msg, problems=["params: object_type"])
        try:
            return rule.params_model.model_validate(dict(raw))
        except PydanticValidationError as exc:
            msg = f"invalid parameters for rule type {rule_type!r}"
            raise InvalidRuleParamsError(msg, problems=_problems(exc)) from None

    def validate_definition(self, rule_type: str, raw: object, *, repeatable: bool) -> BaseModel:
        """:meth:`validate_params`, plus :class:`RepeatableOnlyRuleError` for a one-off
        badge of a rule that awards once per context (``repeatable_only``)."""
        params = self.validate_params(rule_type, raw)
        if not repeatable and is_repeatable_only(self.get(rule_type)):
            msg = f"badges of rule type {rule_type!r} must be repeatable"
            raise RepeatableOnlyRuleError(msg, problems=["is_repeatable: repeatable_required"])
        return params

    def _report(self, badge: CandidateBadge, reason: str, **details: str) -> None:
        key = (badge.id, reason, _fingerprint(badge))
        if key in self._reported:
            return
        self._reported.add(key)
        logger.warning(
            "badge_skipped",
            badge_id=str(badge.id),
            badge_code=badge.code,
            rule_type=badge.rule_type,
            reason=reason,
            **details,
        )

    def triggered(self, badges: Iterable[CandidateBadge], event_type: str) -> list[CandidateBadge]:
        """The badges whose rule ``event_type`` triggers (unknown rule types are reported)."""
        selected = []
        for badge in badges:
            rule = self._rules.get(badge.rule_type)
            if rule is None:
                self._report(badge, REASON_UNKNOWN_RULE_TYPE)
            elif event_type in rule.triggers:
                selected.append(badge)
        return selected

    def _decisions(self, badge: CandidateBadge, facts: BadgeFacts) -> list[AwardDecision]:
        rule = self._rules[badge.rule_type]
        try:
            params = self.validate_params(badge.rule_type, badge.rule_params)
        except RuleDefinitionError:
            self._report(badge, REASON_INVALID_PARAMS)
            return []
        try:
            decisions: object = rule.evaluate(params, facts, repeatable=badge.is_repeatable)
        except Exception as exc:
            self._report(badge, REASON_RULE_FAILED, error_type=type(exc).__name__)
            return []
        valid = _valid_decisions(decisions)
        if valid is None:
            self._report(badge, REASON_INVALID_DECISIONS)
            return []
        return valid

    def evaluate(
        self, badges: Iterable[CandidateBadge], facts: BadgeFacts, *, event_type: str
    ) -> list[EarnedBadge]:
        """Every award the facts justify for the badges ``event_type`` triggers.

        Unusable badges are skipped and reported (module docstring). The
        result holds each ``(badge, context_key)`` once, in catalogue order.
        """
        earned: dict[tuple[uuid.UUID, str], EarnedBadge] = {}
        for badge in self.triggered(badges, event_type):
            for decision in self._decisions(badge, facts):
                earned.setdefault(
                    (badge.id, decision.context_key),
                    EarnedBadge(
                        badge_id=badge.id,
                        badge_code=badge.code,
                        context_key=decision.context_key,
                        contest_id=decision.contest_id,
                    ),
                )
        return list(earned.values())


def builtin_rules() -> list[BadgeRule]:
    """A fresh instance of every built-in rule."""
    return [rule_class() for rule_class in BUILTIN_RULE_CLASSES]


def build_rule_registry(settings: Settings) -> BadgeRuleRegistry:
    """The built-in rules plus ``settings.badges.rule_plugins`` (in that order).

    Raises :class:`~app.core.plugins.PluginLoadError` for a plugin that
    cannot be loaded or is not a usable :class:`BadgeRule`.
    """
    registry = BadgeRuleRegistry(builtin_rules())
    for path in settings.badges.rule_plugins:
        registry.register_plugin(path, settings)
    return registry


@functools.cache
def default_rule_registry() -> BadgeRuleRegistry:
    """The process-wide registry of the process settings (built once; worker start-up
    builds it eagerly)."""
    return build_rule_registry(get_settings())
