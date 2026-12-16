"""Verification rules: the extension point of the hybrid verification pipeline.

A rule is one explainable step of the pipeline (content moderation, duplicate
check, visual recognition, habitat match, external reference, and whatever is
added later). Every rule satisfies :class:`VerificationRule`: it has a
``name`` (the ``verification_logs.rule_name`` and the key of its weight in
``verification.weights``), a ``version``, the pipeline ``step`` it logs
under, an :class:`OnError` policy, and ``async evaluate(ctx, session)``
returning a :class:`RuleResult`.

Open/Closed: the pipeline runs whatever a :class:`RuleRegistry` holds, in
order. A new rule is added by registering it (``registry.register(rule,
after="duplicate_check")``) or by naming its class by import path
(``registry.register_plugin("package.module:ClassName", settings)``); the
pipeline itself is never edited. The adapters behind the built-in rules
(classifier, external reference, moderation stages) are chosen the same way,
by name or import path in ``VerificationSettings``.

Plugins named by import path (``package.module:Name``; :func:`import_object`)
are created by :func:`instantiate_plugin`: a class is instantiated with
``Name.from_settings(settings)`` when it defines that class method (it gets
the full :class:`~app.core.config.Settings`) or ``Name()`` otherwise; any
other object (a module-level instance) is used as it is. Every loaded or
registered component is validated against its protocol first
(:class:`InvalidComponentError` otherwise), so a misconfigured worker fails
at start-up instead of on the first observation.

Inputs: :class:`RuleContext` holds everything a rule may read, built by the
pipeline: the raw point (``latitude``/``longitude``, server side only), the
stored H3 cell and the effective location visibility (a rule never sends
anything location-derived of a ``hidden`` observation off the system), the
media facts (:class:`MediaFacts`, never the media module's internals: this
module does not import ``app.modules.media``), the predictions of the visual
recognition step and the species decided so far.

Errors (FOG-4): a rule whose dependency is temporarily down (model server,
external API) raises :class:`RuleUnavailableError`; the pipeline then applies
the rule's ``on_error`` policy (``retry`` the whole attempt later, or
``skip`` the rule). Any other exception is a bug.

Privacy (FOG-6, KVKK): the raw coordinates and the decoded image are excluded
from ``repr()`` (they would otherwise end up in tracebacks and logs).
:class:`RuleResult` ``details`` are persisted as JSON in
``verification_logs`` and shown to experts: they must be plain JSON values
(:func:`ensure_json_safe`) and never contain coordinates. Error texts that
are persisted or logged are built by :func:`error_text`: the exception class
name and a fixed message, never ``str()`` of an arbitrary exception, a URL or
the repr of an object holding coordinates.
"""

from __future__ import annotations

import importlib
import inspect
import math
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Final, Protocol, cast, runtime_checkable

from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, VerificationSettings
from app.core.enums import LocationVisibility
from app.core.logging import redact_sensitive_text
from app.modules.observations.enums import RejectionReason, StepOutcome, VerificationStep
from app.modules.observations.geo import cell_resolution, validate_coordinates
from app.modules.species.service import SpeciesBrief

# Column sizes of ``verification_logs.rule_name`` / ``rule_version``; the same
# limits apply to the names and versions of stages and adapters, which end up
# in log details and rule versions.
NAME_MAX_LENGTH: Final = 64
VERSION_MAX_LENGTH: Final = 32
_NAME = re.compile(rf"[a-z][a-z0-9_]{{0,{NAME_MAX_LENGTH - 1}}}")
_VERSION = re.compile(rf"[A-Za-z0-9][A-Za-z0-9._+-]{{0,{VERSION_MAX_LENGTH - 1}}}")

# Steps the pipeline and the expert review write themselves; a rule never
# logs under them.
RESERVED_STEPS: Final = frozenset({VerificationStep.AGGREGATE, VerificationStep.EXPERT_DECISION})

# ``package.module:Name`` (the attribute may be a dotted path inside the module).
_IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_]*"
_IMPORT_PATH = re.compile(rf"{_IDENTIFIER}(?:\.{_IDENTIFIER})*:{_IDENTIFIER}(?:\.{_IDENTIFIER})*")

GENERIC_ERROR_MESSAGE: Final = "unexpected error"
MAX_ERROR_TEXT_LENGTH: Final = 500
# Nesting bound of rule details (they are small, flat documents).
MAX_DETAILS_DEPTH: Final = 16


class OnError(StrEnum):
    """What the pipeline does when a rule raises :class:`RuleUnavailableError`.

    ``retry`` - log an ERROR row and retry the whole attempt with backoff
    (expert review once the attempts are exhausted). ``skip`` - log an ERROR
    row and continue without the rule (it is excluded from the score).
    """

    RETRY = "retry"
    SKIP = "skip"


# --- Errors ----------------------------------------------------------------------------------


class RuleUnavailableError(Exception):
    """A dependency of a rule is temporarily unavailable (FOG-4).

    ``message`` must be a fixed text written by the raising code (for
    example ``"GBIF request timed out"``), optionally with the HTTP
    ``status_code`` of the failed call: it is persisted and logged
    (:func:`error_text`). Never pass ``str()`` of another exception, a URL or
    any value derived from the observation.
    """

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(self.safe_text)

    @property
    def safe_text(self) -> str:
        """The fixed message, with the HTTP status code when there is one."""
        if self.status_code is None:
            return self.message
        return f"{self.message} (HTTP {self.status_code})"


class InvalidComponentError(TypeError):
    """An object does not satisfy the protocol it is used as."""


class PluginLoadError(ValueError):
    """An adapter, stage or rule named in the configuration cannot be loaded."""


class RuleRegistrationError(ValueError):
    """A rule cannot be registered or found in a :class:`RuleRegistry`."""


class DuplicateRuleError(RuleRegistrationError):
    """A rule with the same name is already registered."""


class UnknownRuleError(RuleRegistrationError):
    """No rule with the given name is registered."""


def error_text(exc: BaseException, *, fallback: str = GENERIC_ERROR_MESSAGE) -> str:
    """The persistable and loggable text of a rule failure.

    ``"<ExceptionClass>: <fixed message>"``: the fixed message of a
    :class:`RuleUnavailableError` (with its HTTP status code), else
    ``fallback``, which must itself be a fixed text. ``str(exc)`` is never
    used: exception texts can carry URLs, bound parameters or coordinates.
    The result is passed through ``redact_sensitive_text`` and truncated.
    """
    message = exc.safe_text if isinstance(exc, RuleUnavailableError) else fallback
    return redact_sensitive_text(f"{type(exc).__name__}: {message}")[:MAX_ERROR_TEXT_LENGTH]


# --- Value types -----------------------------------------------------------------------------


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def is_unit_interval(value: object) -> bool:
    """True for a finite number (not a bool) within ``[0, 1]``."""
    return _is_number(value) and math.isfinite(cast(float, value)) and 0 <= cast(float, value) <= 1


def ensure_json_safe(value: Any, *, _depth: int = 0) -> None:
    """Raise :class:`TypeError` unless ``value`` is a plain JSON document.

    Allowed: ``str``, ``int``, finite ``float``, ``bool``, ``None``, lists
    and tuples of allowed values, and dicts with ``str`` keys. UUIDs,
    datetimes, enums other than ``str`` subclasses, NaN and infinities are
    refused, so what is stored is exactly what is read back.
    """
    if _depth > MAX_DETAILS_DEPTH:
        msg = f"details are nested deeper than {MAX_DETAILS_DEPTH} levels"
        raise TypeError(msg)
    if value is None or isinstance(value, str | bool | int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            msg = "details must not contain NaN or infinite numbers"
            raise TypeError(msg)
        return
    if isinstance(value, list | tuple):
        for item in value:
            ensure_json_safe(item, _depth=_depth + 1)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                msg = "details keys must be strings"
                raise TypeError(msg)
            ensure_json_safe(item, _depth=_depth + 1)
        return
    msg = f"details must be plain JSON values, not {type(value).__name__}"
    raise TypeError(msg)


@dataclass(frozen=True, slots=True, kw_only=True)
class MediaFacts:
    """What rules may know about the observation's photo.

    Built by the pipeline from the media module's processing result; rules
    never import the media module. ``width``/``height`` describe the decoded
    image; ``phash``/``dhash`` are 64-bit hashes stored as signed integers;
    ``embedding`` is ``None`` when no embedding exists (left out of
    ``repr()``: hundreds of numbers). ``image`` is an EXIF-transposed RGB
    copy held in memory on the server only; it is excluded from ``repr()``
    and from equality.
    """

    media_id: uuid.UUID
    content_type: str
    sha256: str
    phash: int
    dhash: int
    width: int
    height: int
    embedding: tuple[float, ...] | None = field(repr=False)
    image: Image.Image = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class Prediction:
    """One candidate species of the visual recognition step.

    ``species_id`` is set when the classifier knows the encyclopedia entry;
    otherwise the pipeline resolves ``scientific_name`` against the
    encyclopedia. At least one of them is present; ``confidence`` is within
    ``[0, 1]``.
    """

    species_id: uuid.UUID | None
    scientific_name: str | None
    confidence: float

    def __post_init__(self) -> None:
        if not is_unit_interval(self.confidence):
            msg = "prediction confidence must be a finite number within [0, 1]"
            raise ValueError(msg)
        if self.scientific_name is not None and (
            not isinstance(self.scientific_name, str) or not self.scientific_name.strip()
        ):
            msg = "prediction scientific_name must be a non-blank string"
            raise ValueError(msg)
        if self.species_id is None and self.scientific_name is None:
            msg = "a prediction needs a species_id or a scientific_name"
            raise ValueError(msg)

    def to_details(self) -> dict[str, Any]:
        """JSON-safe form for ``verification_logs.details``."""
        return {
            "species_id": str(self.species_id) if self.species_id is not None else None,
            "scientific_name": self.scientific_name,
            "confidence": round(float(self.confidence), 4),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class RuleContext:
    """Everything a rule may read about the observation being verified.

    Built by the pipeline for every attempt; ``predictions`` and
    ``candidate_species`` are filled in (``dataclasses.replace``) once the
    visual recognition step has run. ``latitude``/``longitude`` are the raw
    GPS point: server side only, excluded from ``repr()``, never written to
    results, logs or errors. ``location_cell`` is the stored H3 cell
    (``generalized_grid_id``), ``location_visibility`` the stored effective
    visibility and ``is_sensitive_snapshot`` the stored
    ``is_location_sensitive``.

    The stored cell exists even for a ``hidden`` location (aggregation never
    needs the raw point), but nothing derived from a hidden location may
    leave the system: a rule that sends location information to a third
    party (an external API, say) must not do so when
    :attr:`is_location_hidden` is true.
    """

    observation_id: uuid.UUID
    user_id: uuid.UUID
    attempt: int
    category_code: str | None
    suggested_species_id: uuid.UUID | None
    observed_at: datetime
    latitude: float = field(repr=False)
    longitude: float = field(repr=False)
    location_cell: int
    location_visibility: LocationVisibility
    is_sensitive_snapshot: bool
    media: MediaFacts
    settings: VerificationSettings
    predictions: tuple[Prediction, ...] = ()
    candidate_species: SpeciesBrief | None = None

    def __post_init__(self) -> None:
        if isinstance(self.attempt, bool) or not isinstance(self.attempt, int) or self.attempt < 1:
            msg = "attempt must be a positive integer"
            raise ValueError(msg)
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            msg = "observed_at must be timezone aware"
            raise ValueError(msg)
        # Raises InvalidCoordinatesError, whose message never quotes the values.
        validate_coordinates(self.latitude, self.longitude)
        cell_resolution(self.location_cell)  # ValueError unless an H3 cell
        if not isinstance(self.location_visibility, LocationVisibility):
            msg = "location_visibility must be a LocationVisibility"
            raise TypeError(msg)

    @property
    def is_location_hidden(self) -> bool:
        """Whether the user hid the location: nothing location-derived may leave the system."""
        return self.location_visibility is LocationVisibility.HIDDEN


@dataclass(frozen=True, slots=True, kw_only=True)
class RuleResult:
    """The outcome of one rule evaluation (one ``verification_logs`` row).

    ``score`` is within ``[0, 1]`` or ``None`` (hard gates such as the
    duplicate check have no score; SKIPPED and ERROR results never have one).
    ``hard_failure`` rejects the observation with that reason and requires a
    FAILED outcome. ``review_reasons`` (snake_case machine codes such as
    ``duplicate_conflict``) send the observation to expert review with those
    reasons whatever the score: the pipeline never verifies it automatically.
    A result has either a hard failure or review reasons, never both.
    ``details`` must be plain JSON (:func:`ensure_json_safe`) and never
    contain coordinates. ``predictions`` are returned by the visual
    recognition step for the pipeline to use.
    """

    outcome: StepOutcome
    score: float | None
    explanation: str
    details: dict[str, Any] = field(default_factory=dict)
    hard_failure: RejectionReason | None = None
    review_reasons: tuple[str, ...] = ()
    predictions: tuple[Prediction, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.outcome, StepOutcome):
            msg = "outcome must be a StepOutcome"
            raise TypeError(msg)
        if self.score is not None and not is_unit_interval(self.score):
            msg = "score must be None or a finite number within [0, 1]"
            raise ValueError(msg)
        if self.outcome in {StepOutcome.SKIPPED, StepOutcome.ERROR} and self.score is not None:
            msg = f"a {self.outcome.value} result has no score"
            raise ValueError(msg)
        if self.hard_failure is not None:
            if not isinstance(self.hard_failure, RejectionReason):
                msg = "hard_failure must be a RejectionReason"
                raise TypeError(msg)
            if self.outcome is not StepOutcome.FAILED:
                msg = "a hard failure requires the FAILED outcome"
                raise ValueError(msg)
        if not isinstance(self.review_reasons, tuple) or not all(
            isinstance(reason, str) and _NAME.fullmatch(reason) for reason in self.review_reasons
        ):
            msg = "review_reasons must be a tuple of snake_case codes"
            raise TypeError(msg)
        if self.review_reasons and self.hard_failure is not None:
            msg = "a result cannot both reject the observation and ask for expert review"
            raise ValueError(msg)
        if self.review_reasons and self.outcome is StepOutcome.ERROR:
            msg = "an error result cannot ask for expert review"
            raise ValueError(msg)
        if not isinstance(self.explanation, str):
            msg = "explanation must be a string"
            raise TypeError(msg)
        if not isinstance(self.details, dict):
            msg = "details must be a dict"
            raise TypeError(msg)
        ensure_json_safe(self.details)
        if not all(isinstance(p, Prediction) for p in self.predictions):
            msg = "predictions must be Prediction instances"
            raise TypeError(msg)


# --- Protocol --------------------------------------------------------------------------------


@runtime_checkable
class VerificationRule(Protocol):
    """One step of the verification pipeline (see the module docstring).

    ``name`` is snake_case (at most 64 characters) and unique within a
    registry; ``version`` (at most 32 characters) changes whenever the
    rule's behaviour does, so every logged decision is traceable to it.
    """

    @property
    def name(self) -> str: ...

    @property
    def version(self) -> str: ...

    @property
    def step(self) -> VerificationStep: ...

    @property
    def on_error(self) -> OnError: ...

    async def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult: ...


def validate_identity(component: object, *, kind: str) -> tuple[str, str]:
    """Check ``component.name`` and ``component.version``; return them.

    Shared by rules, moderation stages and adapters: names are snake_case of
    at most 64 characters, versions at most 32 characters of letters,
    digits and ``._+-``.
    """
    name = getattr(component, "name", None)
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        msg = (
            f"{kind} {type(component).__name__} needs a snake_case 'name' "
            f"of at most {NAME_MAX_LENGTH} characters"
        )
        raise InvalidComponentError(msg)
    version = getattr(component, "version", None)
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        msg = (
            f"{kind} {name!r} needs a 'version' of at most {VERSION_MAX_LENGTH} letters, "
            "digits or '._+-'"
        )
        raise InvalidComponentError(msg)
    return name, version


def require_coroutine_method(component: object, method: str, *, kind: str) -> None:
    """Check that ``component.<method>`` is an ``async def`` method."""
    candidate = getattr(component, method, None)
    if not callable(candidate) or not inspect.iscoroutinefunction(candidate):
        name = getattr(component, "name", type(component).__name__)
        msg = f"{kind} {name!r} must define 'async def {method}(...)'"
        raise InvalidComponentError(msg)


def validate_rule(rule: object) -> VerificationRule:
    """Return ``rule`` if it satisfies :class:`VerificationRule`, else raise.

    Raises :class:`InvalidComponentError` for a bad name or version, a step
    that is not a :class:`VerificationStep` or is reserved for the pipeline
    (``aggregate``, ``expert_decision``), an ``on_error`` that is not an
    :class:`OnError`, or a missing ``async def evaluate``.
    """
    name, _ = validate_identity(rule, kind="rule")
    step = getattr(rule, "step", None)
    if not isinstance(step, VerificationStep):
        msg = f"rule {name!r} needs a 'step' that is a VerificationStep"
        raise InvalidComponentError(msg)
    if step in RESERVED_STEPS:
        msg = f"rule {name!r} cannot use the step {step.value!r}: it is reserved for the pipeline"
        raise InvalidComponentError(msg)
    if not isinstance(getattr(rule, "on_error", None), OnError):
        msg = f"rule {name!r} needs an 'on_error' that is an OnError"
        raise InvalidComponentError(msg)
    require_coroutine_method(rule, "evaluate", kind="rule")
    return cast(VerificationRule, rule)


# --- Plugins ---------------------------------------------------------------------------------


def is_import_path(value: str) -> bool:
    """True if ``value`` has the form ``package.module:Name``."""
    return bool(_IMPORT_PATH.fullmatch(value))


def import_object(path: str) -> object:
    """Import ``package.module:Name`` (``Name`` may be dotted) and return the object.

    Raises :class:`PluginLoadError` for a malformed path, a module that
    cannot be imported or a missing attribute. Import paths come from the
    operator's configuration, never from requests.
    """
    if not is_import_path(path):
        msg = f"invalid import path {path!r}: expected 'package.module:Name'"
        raise PluginLoadError(msg)
    module_name, _, qualified_name = path.partition(":")
    try:
        target: object = importlib.import_module(module_name)
    except ImportError as exc:
        msg = f"cannot import module {module_name!r} of {path!r}"
        raise PluginLoadError(msg) from exc
    for attribute in qualified_name.split("."):
        try:
            target = getattr(target, attribute)
        except AttributeError:
            msg = f"{path!r} does not exist: {attribute!r} not found"
            raise PluginLoadError(msg) from None
    return target


def instantiate_plugin(path: str, settings: Settings) -> object:
    """Load the object named by ``path`` and create the plugin instance.

    A class is instantiated with ``cls.from_settings(settings)`` when it
    defines that method, else with ``cls()``; any other object is returned
    as it is (a ready instance). A failing constructor raises
    :class:`PluginLoadError` naming only the exception class (its text may
    quote configuration values).
    """
    target = import_object(path)
    if not isinstance(target, type):
        return target
    factory = getattr(target, "from_settings", None)
    try:
        if callable(factory):
            return factory(settings)
        return target()
    except Exception as exc:
        msg = f"cannot create {path!r}: {type(exc).__name__}"
        raise PluginLoadError(msg) from exc


def load_rule(path: str, settings: Settings) -> VerificationRule:
    """Create and validate the rule named by ``package.module:Name``."""
    rule = instantiate_plugin(path, settings)
    try:
        return validate_rule(rule)
    except InvalidComponentError as exc:
        msg = f"{path!r} is not a valid verification rule: {exc}"
        raise PluginLoadError(msg) from exc


# --- Registry --------------------------------------------------------------------------------


class RuleRegistry:
    """The ordered set of rules the pipeline runs.

    Rules run in registration order. ``register(rule)`` appends;
    ``register(rule, after="name")`` inserts the rule directly after the
    named one (so two rules registered after the same anchor run in the
    reverse order of their registration). Names are unique. ``rules()``
    returns an immutable snapshot: a pipeline run is never affected by later
    registrations.
    """

    def __init__(self, rules: Iterable[VerificationRule] = ()) -> None:
        self._rules: list[VerificationRule] = []
        for rule in rules:
            self.register(rule)

    def _index(self, name: str) -> int:
        for index, rule in enumerate(self._rules):
            if rule.name == name:
                return index
        msg = f"no rule named {name!r} is registered"
        raise UnknownRuleError(msg)

    def register(self, rule: VerificationRule, *, after: str | None = None) -> None:
        """Add ``rule`` at the end, or directly after the rule named ``after``.

        Raises :class:`InvalidComponentError` for an invalid rule,
        :class:`DuplicateRuleError` for a name already registered and
        :class:`UnknownRuleError` for an unknown ``after``.
        """
        validated = validate_rule(rule)
        if validated.name in self:
            msg = f"a rule named {validated.name!r} is already registered"
            raise DuplicateRuleError(msg)
        if after is None:
            self._rules.append(validated)
        else:
            self._rules.insert(self._index(after) + 1, validated)

    def register_plugin(
        self, path: str, settings: Settings, *, after: str | None = None
    ) -> VerificationRule:
        """Load the rule named by ``package.module:Name`` and register it."""
        rule = load_rule(path, settings)
        self.register(rule, after=after)
        return rule

    def replace(self, rule: VerificationRule) -> VerificationRule:
        """Put ``rule`` in the place of the registered rule of the same name; return the old one.

        For a new implementation or version of an existing step. Raises
        :class:`UnknownRuleError` if no rule has that name.
        """
        validated = validate_rule(rule)
        index = self._index(validated.name)
        previous = self._rules[index]
        self._rules[index] = validated
        return previous

    def get(self, name: str) -> VerificationRule:
        """The rule named ``name`` (:class:`UnknownRuleError` if absent)."""
        return self._rules[self._index(name)]

    def rules(self) -> tuple[VerificationRule, ...]:
        """The registered rules in execution order (a snapshot)."""
        return tuple(self._rules)

    def names(self) -> tuple[str, ...]:
        """The names of the registered rules in execution order."""
        return tuple(rule.name for rule in self._rules)

    def __contains__(self, name: object) -> bool:
        return any(rule.name == name for rule in self._rules)

    def __len__(self) -> int:
        return len(self._rules)
