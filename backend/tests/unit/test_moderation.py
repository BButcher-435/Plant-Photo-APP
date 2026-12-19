"""The ``ContentModerationPipeline`` framework (``app.core.moderation``)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest

from app.core import moderation
from app.core.config import Environment, Settings
from app.core.errors import ContentRejectedError, ModerationServiceUnavailableError
from app.core.moderation import (
    ContentModerationPipeline,
    ContentSurface,
    DisabledImageModeration,
    ImageSubject,
    InvalidModerationRuleError,
    MockImageModeration,
    ModerationCategory,
    ModerationDecision,
    ModerationRuleRegistry,
    ModerationUnavailableError,
    ModerationVerdict,
    RuleFinding,
    TextSubject,
    build_moderation_pipeline,
    get_moderation_pipeline,
    load_image_adapter,
    require_allowed_image,
    require_allowed_text,
    warn_if_mock_image_adapter,
)
from app.core.plugins import PluginLoadError
from tests import moderation_doubles
from tests.factories.moderation import (
    REJECT_ALL_IMAGES,
    REJECT_ALL_TEXT,
    REVIEW_ALL_IMAGES,
    REVIEW_ALL_TEXT,
    UNAVAILABLE_IMAGES,
    UNAVAILABLE_TEXT,
    image_subject,
    moderation_pipeline,
    text_subject,
    with_moderation,
)
from tests.logs import capture_module_logs

SECRET_TEXT = "gizli içerik 38.55120, 27.40130"


@pytest.fixture(autouse=True)
def forget_seen_subjects() -> None:
    moderation_doubles.reset()


class _Rule:
    """A configurable text rule recording its calls."""

    version: ClassVar[str] = "1"
    kind: ClassVar[str] = "text"

    def __init__(
        self,
        name: str,
        verdict: ModerationVerdict | None,
        *,
        surfaces: frozenset[ContentSurface] = frozenset(ContentSurface),
        calls: list[str] | None = None,
    ) -> None:
        self.name = name
        self.surfaces = surfaces
        self._verdict = verdict
        self.calls = calls if calls is not None else []

    async def check(self, subject: TextSubject) -> RuleFinding | None:
        self.calls.append(self.name)
        if self._verdict is None:
            return None
        return RuleFinding(
            rule=self.name,
            version="1",
            verdict=self._verdict,
            code=f"{self.name}_code",
            category=ModerationCategory.SPAM,
            details={"count": 1},
        )


def _pipeline(*rules: Any) -> ContentModerationPipeline:
    registry = ModerationRuleRegistry()
    for rule in rules:
        registry.register(rule)
    return ContentModerationPipeline(registry)


# --- Types ------------------------------------------------------------------------


def test_surfaces_and_privacy() -> None:
    assert {surface.value for surface in ContentSurface} == {
        "post",
        "comment",
        "message",
        "profile",
        "identity",
        "observation_note",
    }
    assert [surface for surface in ContentSurface if surface.is_private] == [ContentSurface.MESSAGE]


def test_verdicts_are_ordered_by_severity() -> None:
    assert (
        ModerationVerdict.ALLOW.severity
        < ModerationVerdict.REVIEW.severity
        < ModerationVerdict.REJECT.severity
    )


def test_subjects_never_show_their_content_in_repr() -> None:
    text = text_subject(SECRET_TEXT)
    image = image_subject()

    assert SECRET_TEXT not in repr(text)
    assert "PIL" not in repr(image)


def test_the_primary_finding_is_the_first_of_the_decision_verdict() -> None:
    review = RuleFinding("a", "1", ModerationVerdict.REVIEW, "a", ModerationCategory.SPAM, {})
    reject = RuleFinding("b", "1", ModerationVerdict.REJECT, "b", ModerationCategory.ABUSE, {})

    assert ModerationDecision(ModerationVerdict.REJECT, (review, reject)).primary is reject
    assert ModerationDecision(ModerationVerdict.REVIEW, (review,)).primary is review
    assert ModerationDecision(ModerationVerdict.ALLOW, ()).primary is None


def test_unavailable_errors_keep_a_fixed_text() -> None:
    plain = ModerationUnavailableError("classifier unreachable")
    with_status = ModerationUnavailableError("classifier unreachable", status_code=502)

    assert plain.safe_text == "classifier unreachable"
    assert with_status.safe_text == "classifier unreachable (HTTP 502)"
    assert with_status.status_code == 502


# --- Semantics --------------------------------------------------------------------


async def test_no_rules_allow_everything() -> None:
    decision = await _pipeline().moderate_text(text_subject("merhaba"))

    assert decision == ModerationDecision(ModerationVerdict.ALLOW, ())


async def test_the_decision_takes_the_highest_severity() -> None:
    calls: list[str] = []
    pipeline = _pipeline(
        _Rule("passes", None, calls=calls),
        _Rule("doubts", ModerationVerdict.REVIEW, calls=calls),
        _Rule("also_passes", None, calls=calls),
    )

    decision = await pipeline.moderate_text(text_subject("merhaba"))

    assert decision.verdict is ModerationVerdict.REVIEW
    assert [finding.rule for finding in decision.findings] == ["doubts"]
    assert calls == ["passes", "doubts", "also_passes"]


async def test_the_first_reject_stops_the_run() -> None:
    calls: list[str] = []
    pipeline = _pipeline(
        _Rule("doubts", ModerationVerdict.REVIEW, calls=calls),
        _Rule("rejects", ModerationVerdict.REJECT, calls=calls),
        _Rule("never_runs", ModerationVerdict.REJECT, calls=calls),
    )

    decision = await pipeline.moderate_text(text_subject("merhaba"))

    assert decision.verdict is ModerationVerdict.REJECT
    assert [finding.rule for finding in decision.findings] == ["doubts", "rejects"]
    assert decision.primary is not None and decision.primary.rule == "rejects"
    assert calls == ["doubts", "rejects"]


async def test_review_is_dropped_on_private_surfaces_but_reject_applies() -> None:
    reviewing = _pipeline(_Rule("doubts", ModerationVerdict.REVIEW))
    rejecting = _pipeline(_Rule("rejects", ModerationVerdict.REJECT))
    message = text_subject("merhaba", surface=ContentSurface.MESSAGE)

    assert (await reviewing.moderate_text(message)).verdict is ModerationVerdict.ALLOW
    assert (await reviewing.moderate_text(message)).findings == ()
    assert (await rejecting.moderate_text(message)).verdict is ModerationVerdict.REJECT
    post = text_subject("merhaba", surface=ContentSurface.POST)
    assert (await reviewing.moderate_text(post)).verdict is ModerationVerdict.REVIEW


async def test_only_rules_of_the_subject_surface_run() -> None:
    calls: list[str] = []
    pipeline = _pipeline(
        _Rule(
            "posts_only",
            ModerationVerdict.REJECT,
            surfaces=frozenset({ContentSurface.POST}),
            calls=calls,
        ),
        _Rule("everywhere", None, calls=calls),
    )

    decision = await pipeline.moderate_text(text_subject("x", surface=ContentSurface.PROFILE))

    assert decision.verdict is ModerationVerdict.ALLOW
    assert calls == ["everywhere"]


async def test_image_rules_and_text_rules_are_separate() -> None:
    pipeline = moderation_pipeline(
        Settings(_env_file=None), text_rules=[REJECT_ALL_TEXT], image_rules=[REVIEW_ALL_IMAGES]
    )

    text = await pipeline.moderate_text(text_subject("merhaba"))
    image = await pipeline.moderate_image(image_subject())

    assert text.verdict is ModerationVerdict.REJECT
    assert image.verdict is ModerationVerdict.REVIEW
    assert len(moderation_doubles.RejectAllText.seen) == 1
    assert len(moderation_doubles.ReviewAllImages.seen) == 1
    assert pipeline.registry.names == ("reject_all_text", "review_all_images")


async def test_unavailable_rules_propagate() -> None:
    pipeline = moderation_pipeline(
        Settings(_env_file=None), text_rules=[UNAVAILABLE_TEXT], image_rules=[UNAVAILABLE_IMAGES]
    )

    with pytest.raises(ModerationUnavailableError):
        await pipeline.moderate_text(text_subject("merhaba"))
    with pytest.raises(ModerationUnavailableError):
        await pipeline.moderate_image(image_subject())


class _BadResult(_Rule):
    def __init__(self, result: object) -> None:
        super().__init__("bad_result", None)
        self._result = result

    async def check(self, subject: TextSubject) -> Any:
        return self._result


@pytest.mark.parametrize(
    "result",
    [
        "reject",
        {"verdict": "reject"},
        RuleFinding("bad_result", "1", ModerationVerdict.ALLOW, "x", ModerationCategory.SPAM, {}),
    ],
)
async def test_invalid_rule_results_raise(result: object) -> None:
    with pytest.raises(InvalidModerationRuleError, match="bad_result"):
        await _pipeline(_BadResult(result)).moderate_text(text_subject("merhaba"))


async def test_decisions_are_logged_without_the_text() -> None:
    pipeline = _pipeline(_Rule("doubts", ModerationVerdict.REVIEW))

    with capture_module_logs(moderation) as logs:
        await pipeline.moderate_text(text_subject(SECRET_TEXT))

    assert logs == [
        {
            "event": "content_moderation_decision",
            "kind": "text",
            "surface": "post",
            "verdict": "review",
            "rules": ["doubts"],
            "codes": ["doubts_code"],
            "log_level": "info",
        }
    ]
    assert SECRET_TEXT not in repr(logs)


# --- Registry ---------------------------------------------------------------------


def test_registry_keeps_order_and_inserts_after_a_named_rule() -> None:
    registry = ModerationRuleRegistry()
    registry.register(_Rule("first", None))
    registry.register(_Rule("third", None))
    registry.register(_Rule("second", None), after="first")
    registry.register(_Rule("fourth", None), after="third")

    assert registry.names == ("first", "second", "third", "fourth")
    assert [rule.name for rule in registry.text_rules_for(ContentSurface.POST)] == [
        "first",
        "second",
        "third",
        "fourth",
    ]
    assert registry.image_rules_for(ContentSurface.POST) == ()


def test_registry_rejects_duplicates_and_unknown_anchors() -> None:
    registry = ModerationRuleRegistry()
    registry.register(_Rule("only", None))

    with pytest.raises(PluginLoadError, match="twice"):
        registry.register(_Rule("only", None))
    with pytest.raises(PluginLoadError, match="unknown rule 'missing'"):
        registry.register(_Rule("other", None), after="missing")
    image_rule = moderation_doubles.RejectAllImages()
    with pytest.raises(PluginLoadError, match="text rule"):
        registry.register(image_rule, after="only")


class _NoName:
    version = "1"
    surfaces = frozenset(ContentSurface)
    kind = "text"

    async def check(self, subject: TextSubject) -> None:
        return None


class _SyncCheck:
    name = "sync_check"
    version = "1"
    surfaces = frozenset(ContentSurface)
    kind = "text"

    def check(self, subject: TextSubject) -> None:
        return None


class _NoSurfaces(_Rule):
    def __init__(self) -> None:
        super().__init__("no_surfaces", None, surfaces=frozenset())


class _NoKind:
    name = "no_kind"
    version = "1"
    surfaces = frozenset(ContentSurface)

    async def check(self, subject: TextSubject) -> None:
        return None


@pytest.mark.parametrize(
    ("rule", "message"),
    [
        (_NoName(), "name"),
        (_SyncCheck(), "async def check"),
        (_NoSurfaces(), "surfaces"),
        (_NoKind(), "kind"),
    ],
)
def test_registry_checks_the_rule_protocol(rule: Any, message: str) -> None:
    with pytest.raises(InvalidModerationRuleError, match=message):
        ModerationRuleRegistry().register(rule)


def test_a_declared_kind_must_match_the_registration() -> None:
    registry = ModerationRuleRegistry()

    with pytest.raises(InvalidModerationRuleError, match="image rule, not a text rule"):
        registry.register(moderation_doubles.RejectAllImages(), kind="text")
    registry.register(_NoKind(), kind="text")
    assert registry.names == ("no_kind",)


# --- Building from settings -------------------------------------------------------


def test_build_loads_rules_by_import_path() -> None:
    settings = with_moderation(
        Settings(_env_file=None),
        text_rules=[REVIEW_ALL_TEXT, REJECT_ALL_TEXT],
        image_rules=[REJECT_ALL_IMAGES],
    )

    pipeline = build_moderation_pipeline(settings)

    assert pipeline.registry.names == ("review_all_text", "reject_all_text", "reject_all_images")


def test_build_uses_builtin_factories_with_the_adapter() -> None:
    received: list[tuple[Settings, object]] = []

    def factory(settings: Settings, adapter: Any) -> Any:
        received.append((settings, adapter))
        return _Rule("builtin_rule", None)

    settings = with_moderation(Settings(_env_file=None), text_rules=["builtin_rule"])

    pipeline = build_moderation_pipeline(settings, builtins={"builtin_rule": factory})

    assert pipeline.registry.names == ("builtin_rule",)
    assert len(received) == 1
    assert received[0][0] is settings
    assert isinstance(received[0][1], DisabledImageModeration)


class BrokenRule:
    """A plugin whose constructor fails (its message quotes configuration)."""

    def __init__(self) -> None:
        msg = "secret configuration value"
        raise RuntimeError(msg)


@pytest.mark.parametrize(
    ("text_rules", "image_rules", "message"),
    [
        (["no_such_rule"], [], "unknown moderation rule 'no_such_rule'"),
        ([REJECT_ALL_IMAGES], [], "violates its protocol"),
        ([], [REJECT_ALL_TEXT], "violates its protocol"),
        (["tests.moderation_doubles:Missing"], [], "does not exist"),
        (["tests.unit.test_moderation:BrokenRule"], [], "cannot create"),
    ],
)
def test_build_fails_for_misconfigured_rules(
    text_rules: list[str], image_rules: list[str], message: str
) -> None:
    settings = with_moderation(
        Settings(_env_file=None), text_rules=text_rules, image_rules=image_rules
    )

    with pytest.raises(PluginLoadError, match=message):
        build_moderation_pipeline(settings)


def test_build_fails_for_a_failing_builtin_factory() -> None:
    def broken(settings: Settings, adapter: Any) -> Any:
        raise RuntimeError("config value: secret")

    settings = with_moderation(Settings(_env_file=None), text_rules=["broken"])

    with pytest.raises(PluginLoadError, match="RuntimeError") as caught:
        build_moderation_pipeline(settings, builtins={"broken": broken})
    assert "secret" not in str(caught.value)


def test_a_duplicate_rule_name_fails_the_build() -> None:
    def same(settings: Settings, adapter: Any) -> Any:
        return moderation_doubles.RejectAllText()

    settings = with_moderation(
        Settings(_env_file=None), text_rules=[REJECT_ALL_TEXT, "reject_alias"]
    )

    with pytest.raises(PluginLoadError, match="twice"):
        build_moderation_pipeline(settings, builtins={"reject_alias": same})


# --- Adapters ---------------------------------------------------------------------


async def test_the_none_adapter_returns_no_labels() -> None:
    adapter = load_image_adapter("none", Settings(_env_file=None))

    assert isinstance(adapter, DisabledImageModeration)
    assert await adapter.classify(image_subject()) == {}


async def test_the_mock_adapter_is_deterministic_by_sha256() -> None:
    digest = "ab" * 32
    settings = with_moderation(Settings(_env_file=None), mock_image_labels={digest: {"nsfw": 0.95}})

    adapter = load_image_adapter("mock", settings)

    assert isinstance(adapter, MockImageModeration)
    assert await adapter.classify(image_subject(sha256=digest)) == {"nsfw": 0.95}
    assert await adapter.classify(image_subject(sha256="cd" * 32)) == {}


class PluginAdapter:
    name: ClassVar[str] = "plugin_adapter"
    version: ClassVar[str] = "2"

    async def classify(self, subject: ImageSubject) -> Mapping[str, float]:
        return {"violence": 0.5}


class NotAnAdapter:
    name: ClassVar[str] = "not_an_adapter"
    version: ClassVar[str] = "1"


async def test_adapters_load_by_import_path() -> None:
    settings = Settings(_env_file=None)

    adapter = load_image_adapter("tests.unit.test_moderation:PluginAdapter", settings)

    assert await adapter.classify(image_subject()) == {"violence": 0.5}
    with pytest.raises(PluginLoadError, match="violates its protocol"):
        load_image_adapter("tests.unit.test_moderation:NotAnAdapter", settings)


def test_the_mock_adapter_warns_only_outside_development_and_test() -> None:
    settings = with_moderation(Settings(_env_file=None), image_adapter="mock")
    production = settings.model_copy(update={"environment": Environment.PRODUCTION})
    production_none = Settings(_env_file=None).model_copy(
        update={"environment": Environment.PRODUCTION}
    )

    with capture_module_logs(moderation) as logs:
        assert warn_if_mock_image_adapter(settings) is False
        assert warn_if_mock_image_adapter(production_none) is False
        assert warn_if_mock_image_adapter(production) is True

    assert [entry["event"] for entry in logs] == ["moderation_mock_adapter_in_use"]
    assert logs[0]["log_level"] == "warning"


# --- Strict surface policy helpers ------------------------------------------------


async def test_strict_text_policy_rejects_review_and_reject() -> None:
    settings = Settings(_env_file=None)
    for rule, code in (
        (REJECT_ALL_TEXT, "reject_all_text_hit"),
        (REVIEW_ALL_TEXT, "review_all_text_hit"),
    ):
        pipeline = moderation_pipeline(settings, text_rules=[rule])
        with pytest.raises(ContentRejectedError) as caught:
            await require_allowed_text(
                pipeline, [text_subject("ad", surface=ContentSurface.IDENTITY)]
            )
        assert caught.value.status_code == 422
        assert caught.value.code == "content_rejected"
        assert caught.value.extensions == {"rule": code.removesuffix("_hit"), "finding_code": code}

    await require_allowed_text(moderation_pipeline(settings), [text_subject("ad")])


async def test_strict_text_policy_answers_503_when_moderation_is_unreachable() -> None:
    pipeline = moderation_pipeline(Settings(_env_file=None), text_rules=[UNAVAILABLE_TEXT])

    with (
        capture_module_logs(moderation) as logs,
        pytest.raises(ModerationServiceUnavailableError) as caught,
    ):
        await require_allowed_text(pipeline, [text_subject(SECRET_TEXT)])

    assert caught.value.status_code == 503
    assert caught.value.code == "moderation_unavailable"
    assert caught.value.headers == {"Retry-After": "30"}
    assert logs[0]["event"] == "content_moderation_unavailable"
    assert SECRET_TEXT not in repr(logs)


async def test_strict_image_policy() -> None:
    settings = Settings(_env_file=None)

    with pytest.raises(ContentRejectedError):
        await require_allowed_image(
            moderation_pipeline(settings, image_rules=[REVIEW_ALL_IMAGES]), image_subject()
        )
    with pytest.raises(ModerationServiceUnavailableError):
        await require_allowed_image(
            moderation_pipeline(settings, image_rules=[UNAVAILABLE_IMAGES]), image_subject()
        )
    await require_allowed_image(moderation_pipeline(settings), image_subject())


async def test_strict_policy_checks_every_subject() -> None:
    author = uuid.uuid4()
    pipeline = _pipeline(_Rule("passes", None))

    await require_allowed_text(
        pipeline,
        [
            text_subject("kullanici", surface=ContentSurface.IDENTITY, author_id=author),
            text_subject("Ad Soyad", surface=ContentSurface.IDENTITY, author_id=author),
        ],
    )


# --- Dependency -------------------------------------------------------------------


async def test_the_dependency_returns_the_lifespan_pipeline() -> None:
    pipeline = _pipeline()
    request: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(moderation_pipeline=pipeline))
    )

    assert await get_moderation_pipeline(request) is pipeline
    with pytest.raises(RuntimeError, match="lifespan"):
        await get_moderation_pipeline(
            SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))  # type: ignore[arg-type]
        )
