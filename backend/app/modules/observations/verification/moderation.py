"""Content moderation: an ordered pipeline of independent image checks.

A :class:`ModerationStage` inspects the observation's photo
(:class:`~app.modules.observations.verification.rules.MediaFacts`) and
returns a :class:`StageVerdict`. :class:`ContentModerationPipeline` runs its
stages in order and stops at the first failure; the ``content_moderation``
rule turns a failure into a hard rejection with the stage's reason.

Built-in stages:

* ``integrity`` (:class:`IntegrityStage`): the format is one the platform
  accepts, the decoded image is readable and matches the recorded
  dimensions, and the recorded hashes are well formed.
* ``quality`` (:class:`QualityStage`): the shorter side is at least
  ``media.min_image_side_px`` and the image is not almost uniform (a lens
  cap, a blank screen): the grayscale standard deviation of a downscaled copy
  must reach ``min_grayscale_stddev``.

Both reject with ``low_quality``. Stages are chosen by
``verification.moderation_stages``: built-in names or import paths
``package.module:ClassName`` (loaded like every plugin, see
:func:`~app.modules.observations.verification.rules.instantiate_plugin`).
Future detectors (NSFW, AI-generated images, spam) are new stages; nothing
here changes. A stage whose remote dependency is down raises
:class:`~app.modules.observations.verification.rules.RuleUnavailableError`;
the pipeline does not catch it (the rule's ``on_error`` policy applies).

Stage verdict ``details`` end up in ``verification_logs`` and in the expert
panel: plain JSON, never coordinates or image content.
"""

from __future__ import annotations

import functools
import hashlib
import math
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Final, Protocol, cast, runtime_checkable

import anyio
from PIL import Image, ImageStat

from app.core.config import Settings
from app.core.storage import IMAGE_CONTENT_TYPES
from app.modules.observations.enums import RejectionReason
from app.modules.observations.verification.rules import (
    InvalidComponentError,
    MediaFacts,
    PluginLoadError,
    ensure_json_safe,
    instantiate_plugin,
    is_import_path,
    require_coroutine_method,
    validate_identity,
)

# Images whose downscaled grayscale standard deviation (0..255 scale) is
# below this are "almost uniform". Photographs of nature subjects are far
# above it (typically 30-70); a covered lens or a blank frame is below.
DEFAULT_MIN_GRAYSCALE_STDDEV: Final = 5.0
# Longest side of the copy the uniformity check measures: enough for a
# stable statistic, cheap for a 50-megapixel original.
DEFAULT_ANALYSIS_PX: Final = 512

_SHA256_HEX = re.compile(rf"[0-9a-f]{{{hashlib.sha256().digest_size * 2}}}")
_INT64_MIN: Final = -(2**63)
_INT64_MAX: Final = 2**63 - 1


# --- Value types -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class StageVerdict:
    """The result of one moderation stage.

    A failed verdict carries the :class:`RejectionReason`; a passed one has
    none. ``explanation`` is a short fixed text, ``details`` plain JSON.
    """

    passed: bool
    reason: RejectionReason | None = None
    explanation: str
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.passed and self.reason is not None:
            msg = "a passed verdict has no rejection reason"
            raise ValueError(msg)
        if not self.passed and not isinstance(self.reason, RejectionReason):
            msg = "a failed verdict needs a RejectionReason"
            raise ValueError(msg)
        if not isinstance(self.details, dict):
            msg = "details must be a dict"
            raise TypeError(msg)
        ensure_json_safe(self.details)

    @classmethod
    def ok(cls, explanation: str, details: Mapping[str, Any] | None = None) -> StageVerdict:
        """A passed verdict."""
        return cls(passed=True, explanation=explanation, details=dict(details or {}))

    @classmethod
    def fail(
        cls,
        reason: RejectionReason,
        explanation: str,
        details: Mapping[str, Any] | None = None,
    ) -> StageVerdict:
        """A failed verdict rejecting the observation with ``reason``."""
        return cls(
            passed=False, reason=reason, explanation=explanation, details=dict(details or {})
        )


@runtime_checkable
class ModerationStage(Protocol):
    """One content check (see the module docstring)."""

    @property
    def name(self) -> str: ...

    @property
    def version(self) -> str: ...

    async def check(self, media: MediaFacts) -> StageVerdict: ...


@dataclass(frozen=True, slots=True)
class StageReport:
    """The verdict of a stage that ran, with the stage's identity."""

    stage: str
    version: str
    verdict: StageVerdict

    def to_details(self) -> dict[str, Any]:
        """JSON-safe form for ``verification_logs.details``."""
        return {
            "stage": self.stage,
            "version": self.version,
            "passed": self.verdict.passed,
            "reason": self.verdict.reason.value if self.verdict.reason is not None else None,
            "explanation": self.verdict.explanation,
            "details": self.verdict.details,
        }


@dataclass(frozen=True, slots=True)
class ModerationResult:
    """What the pipeline concluded.

    ``reports`` lists the stages that ran, in order (the stages after a
    failure do not run). ``reason``/``failed_stage`` are set when a stage
    failed.
    """

    passed: bool
    reason: RejectionReason | None
    failed_stage: str | None
    explanation: str
    reports: tuple[StageReport, ...]

    def to_details(self) -> dict[str, Any]:
        """JSON-safe form for ``verification_logs.details``."""
        return {
            "passed": self.passed,
            "failed_stage": self.failed_stage,
            "reason": self.reason.value if self.reason is not None else None,
            "stages": [report.to_details() for report in self.reports],
        }


# --- Pipeline --------------------------------------------------------------------------------


def validate_stage(stage: object) -> ModerationStage:
    """Return ``stage`` if it satisfies :class:`ModerationStage`, else raise
    :class:`~app.modules.observations.verification.rules.InvalidComponentError`."""
    validate_identity(stage, kind="moderation stage")
    require_coroutine_method(stage, "check", kind="moderation stage")
    return cast(ModerationStage, stage)


class ContentModerationPipeline:
    """Runs moderation stages in order and stops at the first failure.

    Stage names are unique. An empty pipeline passes every image (no stage
    configured means no moderation).
    """

    def __init__(self, stages: Iterable[ModerationStage]) -> None:
        validated = tuple(validate_stage(stage) for stage in stages)
        names = [stage.name for stage in validated]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            msg = f"moderation stages must be unique: {', '.join(duplicates)}"
            raise InvalidComponentError(msg)
        self._stages = validated

    @property
    def stages(self) -> tuple[ModerationStage, ...]:
        return self._stages

    @property
    def stage_names(self) -> tuple[str, ...]:
        return tuple(stage.name for stage in self._stages)

    async def check(self, media: MediaFacts) -> ModerationResult:
        """Run the stages on ``media`` until one fails."""
        reports: list[StageReport] = []
        for stage in self._stages:
            verdict = await stage.check(media)
            if not isinstance(verdict, StageVerdict):
                msg = f"moderation stage {stage.name!r} must return a StageVerdict"
                raise InvalidComponentError(msg)
            reports.append(StageReport(stage=stage.name, version=stage.version, verdict=verdict))
            if not verdict.passed:
                return ModerationResult(
                    passed=False,
                    reason=verdict.reason,
                    failed_stage=stage.name,
                    explanation=verdict.explanation,
                    reports=tuple(reports),
                )
        return ModerationResult(
            passed=True,
            reason=None,
            failed_stage=None,
            explanation=f"{len(reports)} moderation stage(s) passed",
            reports=tuple(reports),
        )


# --- Built-in stages -------------------------------------------------------------------------


def _media_type(content_type: str) -> str:
    return content_type.split(";", 1)[0].strip().lower()


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_int64(value: object) -> bool:
    return (
        isinstance(value, int) and not isinstance(value, bool) and _INT64_MIN <= value <= _INT64_MAX
    )


def _pixel_data_loads(image: Image.Image) -> bool:
    try:
        image.load()
    except (OSError, ValueError, SyntaxError):
        return False
    return True


class IntegrityStage:
    """The photo is in an accepted format, decodable and consistently described.

    Fails with ``low_quality`` when the media type is not accepted
    (``allowed_content_types``, by default the upload allowlist), the
    recorded dimensions are not positive, the decoded image does not match
    them (either orientation is accepted: EXIF rotation swaps the sides),
    its pixel data cannot be read, or the recorded SHA-256/pHash/dHash are
    malformed.
    """

    name = "integrity"
    version = "1"

    def __init__(self, *, allowed_content_types: Collection[str] | None = None) -> None:
        allowed = (
            IMAGE_CONTENT_TYPES.keys() if allowed_content_types is None else allowed_content_types
        )
        self._allowed = frozenset(_media_type(value) for value in allowed)
        if not self._allowed:
            msg = "the integrity stage needs at least one allowed content type"
            raise ValueError(msg)

    @classmethod
    def from_settings(cls, settings: Settings) -> IntegrityStage:
        return cls()

    async def check(self, media: MediaFacts) -> StageVerdict:
        reason = RejectionReason.LOW_QUALITY
        media_type = _media_type(media.content_type)
        if media_type not in self._allowed:
            return StageVerdict.fail(reason, "unsupported image format", {"check": "format"})
        if not (_is_positive_int(media.width) and _is_positive_int(media.height)):
            return StageVerdict.fail(reason, "invalid image dimensions", {"check": "dimensions"})
        image = media.image
        if not isinstance(image, Image.Image) or not await anyio.to_thread.run_sync(
            _pixel_data_loads, image
        ):
            return StageVerdict.fail(reason, "image data is not decodable", {"check": "decode"})
        if image.size not in {(media.width, media.height), (media.height, media.width)}:
            return StageVerdict.fail(
                reason, "decoded image does not match its dimensions", {"check": "dimensions"}
            )
        if not (
            isinstance(media.sha256, str)
            and _SHA256_HEX.fullmatch(media.sha256)
            and _is_int64(media.phash)
            and _is_int64(media.dhash)
        ):
            return StageVerdict.fail(
                reason, "image fingerprints are malformed", {"check": "hashes"}
            )
        return StageVerdict.ok(
            "image is intact and in an accepted format",
            {"format": media_type, "width": media.width, "height": media.height},
        )


def grayscale_stddev(image: Image.Image, *, max_side: int = DEFAULT_ANALYSIS_PX) -> float:
    """Standard deviation (0..255) of the grayscale image, downscaled to ``max_side``.

    Downscaling (box filter, ``Image.reduce``) keeps the measurement cheap
    and averages out sensor noise, so a noisy blank frame still reads as
    uniform while real structure survives.
    """
    width, height = image.size
    factor = max(1, math.ceil(max(width, height) / max_side))
    small = image.reduce(factor) if factor > 1 else image
    return float(ImageStat.Stat(small.convert("L")).stddev[0])


class QualityStage:
    """The photo is large enough and not almost uniform.

    Fails with ``low_quality`` when the shorter side is below
    ``min_side_px`` (``media.min_image_side_px``) or the grayscale standard
    deviation of a copy downscaled to ``analysis_px`` is below
    ``min_grayscale_stddev``.
    """

    name = "quality"
    version = "1"

    def __init__(
        self,
        *,
        min_side_px: int,
        min_grayscale_stddev: float = DEFAULT_MIN_GRAYSCALE_STDDEV,
        analysis_px: int = DEFAULT_ANALYSIS_PX,
    ) -> None:
        if not _is_positive_int(min_side_px):
            msg = "min_side_px must be a positive integer"
            raise ValueError(msg)
        if not (math.isfinite(min_grayscale_stddev) and min_grayscale_stddev >= 0):
            msg = "min_grayscale_stddev must be a finite non-negative number"
            raise ValueError(msg)
        if not _is_positive_int(analysis_px):
            msg = "analysis_px must be a positive integer"
            raise ValueError(msg)
        self.min_side_px = min_side_px
        self.min_grayscale_stddev = float(min_grayscale_stddev)
        self.analysis_px = analysis_px

    @classmethod
    def from_settings(cls, settings: Settings) -> QualityStage:
        return cls(min_side_px=settings.media.min_image_side_px)

    async def check(self, media: MediaFacts) -> StageVerdict:
        reason = RejectionReason.LOW_QUALITY
        if not (_is_positive_int(media.width) and _is_positive_int(media.height)):
            return StageVerdict.fail(reason, "invalid image dimensions", {"check": "dimensions"})
        short_side = min(media.width, media.height)
        if short_side < self.min_side_px:
            return StageVerdict.fail(
                reason,
                f"the shorter side is below {self.min_side_px} px",
                {"check": "min_side", "short_side_px": short_side, "min_side_px": self.min_side_px},
            )
        stddev = await anyio.to_thread.run_sync(
            functools.partial(grayscale_stddev, media.image, max_side=self.analysis_px)
        )
        measured = round(stddev, 2)
        if stddev < self.min_grayscale_stddev:
            return StageVerdict.fail(
                reason,
                "the image is almost uniform",
                {
                    "check": "uniformity",
                    "grayscale_stddev": measured,
                    "min_grayscale_stddev": self.min_grayscale_stddev,
                },
            )
        return StageVerdict.ok(
            "image size and contrast are sufficient",
            {"short_side_px": short_side, "grayscale_stddev": measured},
        )


# --- Loading ---------------------------------------------------------------------------------

BUILTIN_STAGES: Final[Mapping[str, Callable[[Settings], ModerationStage]]] = MappingProxyType(
    {
        IntegrityStage.name: IntegrityStage.from_settings,
        QualityStage.name: QualityStage.from_settings,
    }
)


def load_moderation_stage(spec: str, settings: Settings) -> ModerationStage:
    """The stage named by ``spec``: a built-in name or ``package.module:ClassName``.

    Raises :class:`~app.modules.observations.verification.rules.PluginLoadError`
    for an unknown name, an import failure or an object that is not a stage.
    """
    builtin = BUILTIN_STAGES.get(spec)
    if builtin is not None:
        return builtin(settings)
    if not is_import_path(spec):
        known = ", ".join(sorted(BUILTIN_STAGES))
        msg = f"unknown moderation stage {spec!r}: expected one of {known} or 'package.module:Name'"
        raise PluginLoadError(msg)
    stage = instantiate_plugin(spec, settings)
    try:
        return validate_stage(stage)
    except InvalidComponentError as exc:
        msg = f"{spec!r} is not a valid moderation stage: {exc}"
        raise PluginLoadError(msg) from exc


def load_moderation_stages(settings: Settings) -> tuple[ModerationStage, ...]:
    """The stages of ``verification.moderation_stages``, in order."""
    return tuple(
        load_moderation_stage(spec, settings) for spec in settings.verification.moderation_stages
    )


def build_moderation_pipeline(settings: Settings) -> ContentModerationPipeline:
    """The pipeline configured by ``verification.moderation_stages``.

    Raises :class:`~app.modules.observations.verification.rules.PluginLoadError`
    when a stage cannot be loaded or two stages share a name.
    """
    stages = load_moderation_stages(settings)
    try:
        return ContentModerationPipeline(stages)
    except InvalidComponentError as exc:
        msg = f"invalid verification.moderation_stages: {exc}"
        raise PluginLoadError(msg) from exc
