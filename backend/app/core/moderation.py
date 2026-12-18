"""Content moderation of user text and images (``ContentModerationPipeline``, spec 4).

Pure library code shared by the social, messages, settings, auth and
observations modules: no database access and no module import. A pipeline is
an ordered :class:`ModerationRuleRegistry` of text rules and image rules.
Rules and the image classifier adapter are classes registered by name
(built-ins) or loaded by import path through :mod:`app.core.plugins`
(Open/Closed: a new rule or adapter is a new class plus a setting).

Semantics (binding for every caller):

- Every rule registered for the subject's :class:`ContentSurface` runs in
  registry order; the first ``REJECT`` stops the run; otherwise all run and
  the decision takes the highest severity (``ALLOW`` without findings).
- On a private surface (``MESSAGE``) a ``REVIEW`` finding is dropped:
  moderators never see unreported private content. ``REJECT`` applies.
- A rule returning anything but ``RuleFinding | None``, or a finding with
  verdict ``ALLOW``, raises :class:`InvalidModerationRuleError`.
- :class:`ModerationUnavailableError` (a remote rule or adapter is
  unreachable) propagates; each caller applies its surface policy.
- Logs carry rule names, codes and verdicts only, never the text.

The API builds one pipeline per process in the application lifespan
(``app.state.moderation_pipeline``); routers get it through
:func:`get_moderation_pipeline`. This is distinct from the Phase 2
verification stage runner
``app.modules.observations.verification.moderation.ContentModerationPipeline``
(image integrity and quality of observation photos).
"""

from __future__ import annotations

import inspect
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, Final, Literal, Protocol, cast

import structlog
from fastapi import Request

from app.core.errors import ContentRejectedError, ModerationServiceUnavailableError
from app.core.plugins import PluginLoadError, instantiate_plugin, is_import_path

if TYPE_CHECKING:
    from PIL import Image

    from app.core.config import Settings

__all__ = [
    "MOCK_IMAGE_ADAPTER",
    "NO_IMAGE_ADAPTER",
    "BuiltinFactory",
    "ContentModerationPipeline",
    "ContentSurface",
    "DisabledImageModeration",
    "ImageModerationAdapter",
    "ImageModerationRule",
    "ImageSubject",
    "InvalidModerationRuleError",
    "MockImageModeration",
    "ModerationCategory",
    "ModerationDecision",
    "ModerationRuleRegistry",
    "ModerationUnavailableError",
    "ModerationVerdict",
    "RuleFinding",
    "RuleKind",
    "TextModerationRule",
    "TextSubject",
    "build_moderation_pipeline",
    "get_moderation_pipeline",
    "load_image_adapter",
    "require_allowed_image",
    "require_allowed_text",
    "warn_if_mock_image_adapter",
]

logger = structlog.get_logger(__name__)

NO_IMAGE_ADAPTER: Final = "none"
MOCK_IMAGE_ADAPTER: Final = "mock"

RuleKind = Literal["text", "image"]


class ContentSurface(StrEnum):
    """Where a user text or image is shown; rules declare the surfaces they check."""

    POST = "post"
    COMMENT = "comment"
    MESSAGE = "message"
    # bio, location label and the avatar image
    PROFILE = "profile"
    # username and display name, wherever they are set (registration included)
    IDENTITY = "identity"
    # the note of an observation, shown to every viewer of the observation
    OBSERVATION_NOTE = "observation_note"

    @property
    def is_private(self) -> bool:
        """True only for direct messages: ``REVIEW`` findings are dropped there."""
        return self is ContentSurface.MESSAGE


class ModerationVerdict(StrEnum):
    """Outcome of a rule or a decision, ordered by severity."""

    ALLOW = "allow"
    REVIEW = "review"
    REJECT = "reject"

    @property
    def severity(self) -> int:
        return _SEVERITY[self]


_SEVERITY: Final[Mapping[ModerationVerdict, int]] = {
    ModerationVerdict.ALLOW: 0,
    ModerationVerdict.REVIEW: 1,
    ModerationVerdict.REJECT: 2,
}


class ModerationCategory(StrEnum):
    SPAM = "spam"
    ABUSE = "abuse"
    SENSITIVE_LOCATION = "sensitive_location"
    INAPPROPRIATE = "inappropriate"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class TextSubject:
    """A text to moderate; ``author_id`` is None only at registration."""

    surface: ContentSurface
    author_id: uuid.UUID | None
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class ImageSubject:
    """A processed image to moderate (callers build it from ``ProcessedMedia``)."""

    surface: ContentSurface
    author_id: uuid.UUID
    media_id: uuid.UUID
    content_type: str
    width: int
    height: int
    sha256: str
    phash: int
    image: Image.Image = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class RuleFinding:
    """What a rule found: ``REVIEW`` or ``REJECT`` (a passing rule returns None).

    ``details`` is JSON-safe and never holds matched text, a URL or a number
    taken from the content.
    """

    rule: str
    version: str
    verdict: ModerationVerdict
    code: str
    category: ModerationCategory
    details: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ModerationDecision:
    """The highest severity over the findings (``ALLOW`` without findings)."""

    verdict: ModerationVerdict
    findings: tuple[RuleFinding, ...]

    @property
    def primary(self) -> RuleFinding | None:
        """The first finding whose verdict equals the decision's verdict."""
        for finding in self.findings:
            if finding.verdict is self.verdict:
                return finding
        return None


class TextModerationRule(Protocol):
    name: ClassVar[str]
    version: ClassVar[str]
    surfaces: ClassVar[frozenset[ContentSurface]]

    async def check(self, subject: TextSubject) -> RuleFinding | None: ...


class ImageModerationRule(Protocol):
    name: ClassVar[str]
    version: ClassVar[str]
    surfaces: ClassVar[frozenset[ContentSurface]]

    async def check(self, subject: ImageSubject) -> RuleFinding | None: ...


class ImageModerationAdapter(Protocol):
    """Seam for an external image classifier: label -> score in [0, 1]."""

    name: ClassVar[str]
    version: ClassVar[str]

    async def classify(self, subject: ImageSubject) -> Mapping[str, float]: ...


class InvalidModerationRuleError(TypeError):
    """A rule or adapter violates its protocol or returned an invalid result."""


class ModerationUnavailableError(Exception):
    """A remote rule or adapter is unreachable.

    Holds a fixed message and an optional HTTP status; the text of another
    exception is never stored (it may quote content or endpoints).
    """

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(message)

    @property
    def safe_text(self) -> str:
        """The fixed message, with the HTTP status when there is one."""
        if self.status_code is None:
            return self.message
        return f"{self.message} (HTTP {self.status_code})"


BuiltinFactory = Callable[
    ["Settings", ImageModerationAdapter], "TextModerationRule | ImageModerationRule"
]

_RuleCheck = Callable[[Any], Awaitable[object]]


@dataclass(frozen=True, slots=True)
class _Entry:
    name: str
    kind: RuleKind
    surfaces: frozenset[ContentSurface]
    rule: object
    check: _RuleCheck


def _protocol_attributes(component: object) -> tuple[str, str]:
    name = getattr(component, "name", None)
    version = getattr(component, "version", None)
    if not isinstance(name, str) or not name:
        msg = f"{type(component).__name__} must define a non-empty str 'name'"
        raise InvalidModerationRuleError(msg)
    if not isinstance(version, str) or not version:
        msg = f"{name!r} must define a non-empty str 'version'"
        raise InvalidModerationRuleError(msg)
    return name, version


def _async_method(component: object, method: str, name: str) -> Callable[..., Any]:
    bound = getattr(component, method, None)
    if not callable(bound) or not inspect.iscoroutinefunction(bound):
        msg = f"{name!r} must define 'async def {method}(subject)'"
        raise InvalidModerationRuleError(msg)
    return cast(Callable[..., Any], bound)


class ModerationRuleRegistry:
    """Ordered text and image rules with unique names (protocol checked at registration).

    A rule declares its kind with a ``kind`` class attribute (``"text"`` or
    ``"image"``) or the registering code passes ``kind=``
    (:func:`build_moderation_pipeline` passes the list the setting named it in).
    """

    def __init__(self) -> None:
        self._entries: list[_Entry] = []

    def register(
        self,
        rule: TextModerationRule | ImageModerationRule,
        *,
        after: str | None = None,
        kind: RuleKind | None = None,
    ) -> None:
        """Append ``rule``, or insert it right after the rule named ``after``.

        Raises :class:`InvalidModerationRuleError` for a protocol violation and
        :class:`~app.core.plugins.PluginLoadError` for a duplicate name or an
        unknown ``after``.
        """
        name, _ = _protocol_attributes(rule)
        declared = getattr(rule, "kind", None)
        resolved = kind or declared
        if resolved not in ("text", "image"):
            msg = f"{name!r} must declare kind 'text' or 'image'"
            raise InvalidModerationRuleError(msg)
        if declared is not None and declared != resolved:
            msg = f"{name!r} is a {declared} rule, not a {resolved} rule"
            raise InvalidModerationRuleError(msg)
        surfaces = getattr(rule, "surfaces", None)
        if (
            not isinstance(surfaces, frozenset)
            or not surfaces
            or not all(isinstance(surface, ContentSurface) for surface in surfaces)
        ):
            msg = f"{name!r} must define 'surfaces' as a non-empty frozenset of ContentSurface"
            raise InvalidModerationRuleError(msg)
        check = _async_method(rule, "check", name)
        if any(entry.name == name for entry in self._entries):
            msg = f"moderation rule {name!r} is registered twice"
            raise PluginLoadError(msg)
        entry = _Entry(name=name, kind=resolved, surfaces=surfaces, rule=rule, check=check)
        if after is None:
            self._entries.append(entry)
            return
        for index, existing in enumerate(self._entries):
            if existing.name == after:
                if existing.kind != resolved:
                    msg = f"{name!r} cannot follow {after!r}: it is a {existing.kind} rule"
                    raise PluginLoadError(msg)
                self._entries.insert(index + 1, entry)
                return
        msg = f"cannot register {name!r} after unknown rule {after!r}"
        raise PluginLoadError(msg)

    @property
    def names(self) -> tuple[str, ...]:
        """Every registered rule name in registry order."""
        return tuple(entry.name for entry in self._entries)

    def _for(self, kind: RuleKind, surface: ContentSurface) -> tuple[_Entry, ...]:
        return tuple(
            entry for entry in self._entries if entry.kind == kind and surface in entry.surfaces
        )

    def text_rules_for(self, surface: ContentSurface) -> tuple[TextModerationRule, ...]:
        """The text rules that check ``surface``, in registry order."""
        return tuple(cast(TextModerationRule, entry.rule) for entry in self._for("text", surface))

    def image_rules_for(self, surface: ContentSurface) -> tuple[ImageModerationRule, ...]:
        """The image rules that check ``surface``, in registry order."""
        return tuple(cast(ImageModerationRule, entry.rule) for entry in self._for("image", surface))

    def checks_for(
        self, kind: RuleKind, surface: ContentSurface
    ) -> tuple[tuple[str, _RuleCheck], ...]:
        """``(name, bound check)`` pairs of ``kind`` for ``surface``, in registry order."""
        return tuple((entry.name, entry.check) for entry in self._for(kind, surface))


def _validated(result: object, rule_name: str) -> RuleFinding | None:
    if result is None:
        return None
    if not isinstance(result, RuleFinding):
        msg = f"rule {rule_name!r} returned {type(result).__name__}, not RuleFinding | None"
        raise InvalidModerationRuleError(msg)
    if result.verdict is ModerationVerdict.ALLOW or not isinstance(
        result.verdict, ModerationVerdict
    ):
        msg = f"rule {rule_name!r} returned a finding with verdict {result.verdict!r}"
        raise InvalidModerationRuleError(msg)
    return result


class ContentModerationPipeline:
    """Runs the registered rules of a subject's surface (see the module docstring)."""

    def __init__(self, registry: ModerationRuleRegistry) -> None:
        self._registry = registry

    @property
    def registry(self) -> ModerationRuleRegistry:
        return self._registry

    async def moderate_text(self, subject: TextSubject) -> ModerationDecision:
        return await self._run("text", subject.surface, subject)

    async def moderate_image(self, subject: ImageSubject) -> ModerationDecision:
        return await self._run("image", subject.surface, subject)

    async def _run(
        self, kind: RuleKind, surface: ContentSurface, subject: TextSubject | ImageSubject
    ) -> ModerationDecision:
        findings: list[RuleFinding] = []
        for name, check in self._registry.checks_for(kind, surface):
            finding = _validated(await check(subject), name)
            if finding is None:
                continue
            if surface.is_private and finding.verdict is ModerationVerdict.REVIEW:
                continue
            findings.append(finding)
            if finding.verdict is ModerationVerdict.REJECT:
                break
        verdict = max(
            (finding.verdict for finding in findings),
            key=lambda value: value.severity,
            default=ModerationVerdict.ALLOW,
        )
        decision = ModerationDecision(verdict=verdict, findings=tuple(findings))
        if findings:
            logger.info(
                "content_moderation_decision",
                kind=kind,
                surface=surface.value,
                verdict=verdict.value,
                rules=[finding.rule for finding in findings],
                codes=[finding.code for finding in findings],
            )
        return decision


class DisabledImageModeration:
    """Image adapter ``none``: no classifier, every image gets no labels (the default)."""

    name: ClassVar[str] = NO_IMAGE_ADAPTER
    version: ClassVar[str] = "1"

    async def classify(self, subject: ImageSubject) -> Mapping[str, float]:
        return {}


class MockImageModeration:
    """Image adapter ``mock``: deterministic labels from ``moderation.mock_image_labels``.

    Looks the image up by its SHA-256; unknown images get no labels.
    """

    name: ClassVar[str] = MOCK_IMAGE_ADAPTER
    version: ClassVar[str] = "1"

    def __init__(self, labels: Mapping[str, Mapping[str, float]]) -> None:
        self._labels = {digest: dict(scores) for digest, scores in labels.items()}

    @classmethod
    def from_settings(cls, settings: Settings) -> MockImageModeration:
        return cls(settings.moderation.mock_image_labels)

    async def classify(self, subject: ImageSubject) -> Mapping[str, float]:
        return dict(self._labels.get(subject.sha256, {}))


def load_image_adapter(spec: str, settings: Settings) -> ImageModerationAdapter:
    """The adapter named by ``spec``: ``none``, ``mock`` or an import path."""
    if spec == NO_IMAGE_ADAPTER:
        return DisabledImageModeration()
    if spec == MOCK_IMAGE_ADAPTER:
        return MockImageModeration.from_settings(settings)
    adapter = instantiate_plugin(spec, settings)
    try:
        name, _ = _protocol_attributes(adapter)
        _async_method(adapter, "classify", name)
    except InvalidModerationRuleError as exc:
        msg = f"image moderation adapter {spec!r} violates its protocol: {exc}"
        raise PluginLoadError(msg) from None
    return cast(ImageModerationAdapter, adapter)


def _resolve_rule(
    entry: str,
    *,
    builtins: Mapping[str, BuiltinFactory],
    settings: Settings,
    adapter: ImageModerationAdapter,
) -> object:
    if entry in builtins:
        try:
            return builtins[entry](settings, adapter)
        except Exception as exc:
            msg = f"cannot create built-in moderation rule {entry!r}: {type(exc).__name__}"
            raise PluginLoadError(msg) from exc
    if is_import_path(entry):
        return instantiate_plugin(entry, settings)
    msg = f"unknown moderation rule {entry!r}"
    raise PluginLoadError(msg)


def build_moderation_pipeline(
    settings: Settings, *, builtins: Mapping[str, BuiltinFactory] | None = None
) -> ContentModerationPipeline:
    """Build the pipeline of ``settings.moderation`` (fails fast on misconfiguration).

    Every entry of ``text_rules`` / ``image_rules`` is a name in ``builtins``
    (factories get ``(settings, adapter)``; by default the built-in rules
    :data:`app.core.moderation_rules.BUILTIN_RULES`) or an import path loaded
    with :func:`~app.core.plugins.instantiate_plugin`. Raises
    :class:`~app.core.plugins.PluginLoadError` for an unknown name, a
    duplicate or a protocol violation.
    """
    if builtins is None:
        # Imported here: the rules module imports this one.
        from app.core.moderation_rules import BUILTIN_RULES  # noqa: PLC0415

        builtins = BUILTIN_RULES
    factories: Mapping[str, BuiltinFactory] = builtins
    adapter = load_image_adapter(settings.moderation.image_adapter, settings)
    registry = ModerationRuleRegistry()
    configured: tuple[tuple[RuleKind, list[str]], ...] = (
        ("text", settings.moderation.text_rules),
        ("image", settings.moderation.image_rules),
    )
    for kind, entries in configured:
        for entry in entries:
            rule = _resolve_rule(entry, builtins=factories, settings=settings, adapter=adapter)
            try:
                registry.register(cast(TextModerationRule, rule), kind=kind)
            except InvalidModerationRuleError as exc:
                msg = f"moderation rule {entry!r} violates its protocol: {exc}"
                raise PluginLoadError(msg) from None
    return ContentModerationPipeline(registry)


async def get_moderation_pipeline(request: Request) -> ContentModerationPipeline:
    """FastAPI dependency: the pipeline the application lifespan built at start-up.

    A coroutine although it awaits nothing: FastAPI runs a plain function
    dependency in its thread pool, a thread hop on every request.
    """
    pipeline = getattr(request.app.state, "moderation_pipeline", None)
    if not isinstance(pipeline, ContentModerationPipeline):
        msg = "the moderation pipeline is built by the application lifespan"
        raise RuntimeError(msg)
    return pipeline


def warn_if_mock_image_adapter(settings: Settings) -> bool:
    """Log a warning when the mock image adapter runs in staging or production."""
    if not settings.is_production_like or settings.moderation.image_adapter != MOCK_IMAGE_ADAPTER:
        return False
    logger.warning(
        "moderation_mock_adapter_in_use",
        setting="moderation.image_adapter",
        environment=settings.environment.value,
        consequence="image labels are deterministic test values, not a real assessment",
    )
    return True


def _rejection(decision: ModerationDecision) -> ContentRejectedError:
    primary = decision.primary
    assert primary is not None  # a non-ALLOW decision has a finding of its verdict
    return ContentRejectedError(rule=primary.rule, finding_code=primary.code)


async def require_allowed_text(
    pipeline: ContentModerationPipeline, subjects: Iterable[TextSubject]
) -> None:
    """Strict surface policy (``IDENTITY``, ``PROFILE``, ``OBSERVATION_NOTE``) for texts.

    ``REJECT`` or ``REVIEW`` -> 422 ``content_rejected``; an unreachable rule
    -> 503 ``moderation_unavailable`` (logged with the error text only).
    """
    for subject in subjects:
        try:
            decision = await pipeline.moderate_text(subject)
        except ModerationUnavailableError as exc:
            logger.warning(
                "content_moderation_unavailable", surface=subject.surface.value, error=exc.safe_text
            )
            raise ModerationServiceUnavailableError from None
        if decision.verdict is not ModerationVerdict.ALLOW:
            raise _rejection(decision)


async def require_allowed_image(pipeline: ContentModerationPipeline, subject: ImageSubject) -> None:
    """Strict surface policy for an image: ``REJECT``/``REVIEW`` 422, unavailable 503."""
    try:
        decision = await pipeline.moderate_image(subject)
    except ModerationUnavailableError as exc:
        logger.warning(
            "content_moderation_unavailable", surface=subject.surface.value, error=exc.safe_text
        )
        raise ModerationServiceUnavailableError from None
    if decision.verdict is not ModerationVerdict.ALLOW:
        raise _rejection(decision)
