"""Content moderation stages on synthetic images, the pipeline and its loader."""

from __future__ import annotations

import dataclasses
import time
from typing import Any

import pytest
from PIL import Image

from app.core import jsoncodec
from app.core.config import Settings
from app.modules.observations.enums import RejectionReason
from app.modules.observations.verification import moderation
from app.modules.observations.verification.moderation import (
    ContentModerationPipeline,
    IntegrityStage,
    QualityStage,
    StageVerdict,
    build_moderation_pipeline,
    grayscale_stddev,
    load_moderation_stage,
    load_moderation_stages,
)
from app.modules.observations.verification.rules import (
    InvalidComponentError,
    MediaFacts,
    PluginLoadError,
    RuleUnavailableError,
    ensure_json_safe,
)
from tests.unit.observations.verification.helpers import (
    media_facts,
    noise_image,
    noisy_uniform_image,
    two_tone_image,
    uniform_image,
)

LOW_QUALITY = RejectionReason.LOW_QUALITY


def _with_media(settings: Settings, **changes: object) -> Settings:
    return settings.model_copy(update={"media": settings.media.model_copy(update=changes)})


def _with_stages(settings: Settings, stages: list[str]) -> Settings:
    return settings.model_copy(
        update={
            "verification": settings.verification.model_copy(update={"moderation_stages": stages})
        }
    )


class RecordingStage:
    """A stage with a fixed verdict that records the media it saw."""

    version = "1"

    def __init__(self, name: str, verdict: StageVerdict) -> None:
        self.name = name
        self.verdict = verdict
        self.seen: list[MediaFacts] = []

    async def check(self, media: MediaFacts) -> StageVerdict:
        self.seen.append(media)
        return self.verdict


# --- StageVerdict ----------------------------------------------------------------------------


def test_verdicts_carry_a_reason_exactly_when_they_fail() -> None:
    assert StageVerdict.ok("fine").reason is None
    assert StageVerdict.fail(LOW_QUALITY, "blurry").reason is LOW_QUALITY
    with pytest.raises(ValueError, match="no rejection reason"):
        StageVerdict(passed=True, reason=LOW_QUALITY, explanation="x")
    with pytest.raises(ValueError, match="needs a RejectionReason"):
        StageVerdict(passed=False, explanation="x")
    with pytest.raises(ValueError, match="needs a RejectionReason"):
        StageVerdict(passed=False, reason="low_quality", explanation="x")  # type: ignore[arg-type]


def test_verdict_details_must_be_plain_json() -> None:
    with pytest.raises(TypeError, match="details"):
        StageVerdict.ok("x", {"image": noise_image(8, 8)})


# --- Integrity -------------------------------------------------------------------------------


async def test_integrity_passes_an_intact_photo() -> None:
    verdict = await IntegrityStage().check(media_facts())

    assert verdict.passed
    assert verdict.details == {"format": "image/jpeg", "width": 640, "height": 480}


@pytest.mark.parametrize(
    "content_type", ["image/jpeg; charset=binary", "IMAGE/PNG", "image/webp", "image/heic"]
)
async def test_integrity_accepts_the_upload_formats(content_type: str) -> None:
    assert (await IntegrityStage().check(media_facts(content_type=content_type))).passed


@pytest.mark.parametrize(
    "content_type", ["image/gif", "image/svg+xml", "image/tiff", "application/pdf", ""]
)
async def test_integrity_rejects_other_formats(content_type: str) -> None:
    verdict = await IntegrityStage().check(media_facts(content_type=content_type))

    assert not verdict.passed
    assert verdict.reason is LOW_QUALITY
    assert verdict.details == {"check": "format"}


async def test_integrity_allowed_formats_are_configurable() -> None:
    stage = IntegrityStage(allowed_content_types=["Image/PNG"])

    assert (await stage.check(media_facts(content_type="image/png"))).passed
    assert not (await stage.check(media_facts(content_type="image/jpeg"))).passed
    with pytest.raises(ValueError, match="at least one"):
        IntegrityStage(allowed_content_types=[])


@pytest.mark.parametrize(("width", "height"), [(0, 480), (640, -1), (True, 480), (640.0, 480)])
async def test_integrity_rejects_invalid_dimensions(width: Any, height: Any) -> None:
    verdict = await IntegrityStage().check(media_facts(width=width, height=height))

    assert (verdict.passed, verdict.reason) == (False, LOW_QUALITY)
    assert verdict.details == {"check": "dimensions"}


async def test_integrity_accepts_either_orientation_of_the_recorded_size() -> None:
    portrait = noise_image(480, 640)

    assert (await IntegrityStage().check(media_facts(portrait, width=640, height=480))).passed
    mismatch = await IntegrityStage().check(media_facts(portrait, width=600, height=480))
    assert (mismatch.passed, mismatch.details) == (False, {"check": "dimensions"})


async def test_integrity_rejects_unreadable_image_data() -> None:
    closed = noise_image(64, 48)
    closed.close()

    unreadable: list[Any] = [closed, "not an image"]
    for image in unreadable:
        facts = dataclasses.replace(media_facts(noise_image(64, 48)), image=image)
        verdict = await IntegrityStage().check(facts)
        assert (verdict.passed, verdict.reason) == (False, LOW_QUALITY)
        assert verdict.details == {"check": "decode"}


@pytest.mark.parametrize(
    "changes",
    [
        {"sha256": "A" * 64},
        {"sha256": "abc"},
        {"sha256": "g" * 64},
        {"sha256": None},
        {"phash": 2**63},
        {"dhash": -(2**63) - 1},
        {"phash": True},
    ],
)
async def test_integrity_rejects_malformed_fingerprints(changes: dict[str, Any]) -> None:
    verdict = await IntegrityStage().check(media_facts(**changes))

    assert (verdict.passed, verdict.details) == (False, {"check": "hashes"})


async def test_integrity_accepts_the_int64_bounds() -> None:
    facts = media_facts(phash=-(2**63), dhash=2**63 - 1)

    assert (await IntegrityStage().check(facts)).passed


# --- Quality ---------------------------------------------------------------------------------


def test_grayscale_stddev_of_known_images() -> None:
    assert grayscale_stddev(uniform_image()) == 0.0
    assert grayscale_stddev(two_tone_image()) == pytest.approx(127.5, abs=0.5)
    assert grayscale_stddev(noise_image()) > 15


def test_grayscale_stddev_downscales_large_images() -> None:
    large = two_tone_image(6000, 4000)
    started = time.perf_counter()

    value = grayscale_stddev(large, max_side=512)

    assert value == pytest.approx(127.5, abs=1.0)
    assert time.perf_counter() - started < 2.0


async def test_quality_passes_a_detailed_photo() -> None:
    verdict = await QualityStage(min_side_px=320).check(media_facts())

    assert verdict.passed
    assert verdict.details["short_side_px"] == 480
    assert verdict.details["grayscale_stddev"] > 15


async def test_quality_rejects_photos_below_the_minimum_side() -> None:
    stage = QualityStage(min_side_px=320)

    small = await stage.check(media_facts(noise_image(1000, 319)))
    exact = await stage.check(media_facts(noise_image(320, 1000)))

    assert (small.passed, small.reason) == (False, LOW_QUALITY)
    assert small.details == {"check": "min_side", "short_side_px": 319, "min_side_px": 320}
    assert exact.passed


@pytest.mark.parametrize(
    "image",
    [uniform_image(), uniform_image(color=(0, 0, 0)), noisy_uniform_image()],
    ids=["flat-green", "black", "noisy-grey"],
)
async def test_quality_rejects_almost_uniform_images(image: Image.Image) -> None:
    verdict = await QualityStage(min_side_px=320).check(media_facts(image))

    assert (verdict.passed, verdict.reason) == (False, LOW_QUALITY)
    assert verdict.details["check"] == "uniformity"
    assert verdict.details["grayscale_stddev"] < moderation.DEFAULT_MIN_GRAYSCALE_STDDEV


async def test_quality_rejects_invalid_dimensions() -> None:
    verdict = await QualityStage(min_side_px=320).check(media_facts(width=0))

    assert (verdict.passed, verdict.details) == (False, {"check": "dimensions"})


async def test_quality_thresholds_are_configurable() -> None:
    faint = noisy_uniform_image(amplitude=12)
    lenient = QualityStage(min_side_px=16, min_grayscale_stddev=0.5, analysis_px=2048)

    assert (await lenient.check(media_facts(faint))).passed


@pytest.mark.parametrize(
    "arguments",
    [
        {"min_side_px": 0},
        {"min_side_px": True},
        {"min_side_px": 320, "min_grayscale_stddev": -1.0},
        {"min_side_px": 320, "min_grayscale_stddev": float("nan")},
        {"min_side_px": 320, "analysis_px": 0},
    ],
)
def test_quality_validates_its_parameters(arguments: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="must be"):
        QualityStage(**arguments)


def test_quality_minimum_side_comes_from_the_media_settings(settings: Settings) -> None:
    stage = QualityStage.from_settings(_with_media(settings, min_image_side_px=500))

    assert stage.min_side_px == 500


# --- Pipeline --------------------------------------------------------------------------------


async def test_pipeline_runs_stages_in_order_and_stops_at_the_first_failure() -> None:
    first = RecordingStage("first", StageVerdict.ok("fine"))
    failing = RecordingStage("nsfw", StageVerdict.fail(RejectionReason.INAPPROPRIATE, "nsfw"))
    never = RecordingStage("never", StageVerdict.ok("unreachable"))
    pipeline = ContentModerationPipeline([first, failing, never])
    facts = media_facts()

    result = await pipeline.check(facts)

    assert not result.passed
    assert result.reason is RejectionReason.INAPPROPRIATE
    assert result.failed_stage == "nsfw"
    assert result.explanation == "nsfw"
    assert [report.stage for report in result.reports] == ["first", "nsfw"]
    assert first.seen == [facts]
    assert failing.seen == [facts]
    assert never.seen == []


async def test_pipeline_passes_when_every_stage_passes() -> None:
    pipeline = ContentModerationPipeline(
        [RecordingStage("a", StageVerdict.ok("a ok")), RecordingStage("b", StageVerdict.ok("b"))]
    )

    result = await pipeline.check(media_facts())

    assert result.passed
    assert (result.reason, result.failed_stage) == (None, None)
    assert result.explanation == "2 moderation stage(s) passed"


async def test_empty_pipeline_passes() -> None:
    result = await ContentModerationPipeline([]).check(media_facts())

    assert result.passed
    assert result.reports == ()


async def test_pipeline_details_are_plain_json() -> None:
    pipeline = ContentModerationPipeline([IntegrityStage(), QualityStage(min_side_px=320)])

    details = (await pipeline.check(media_facts(uniform_image()))).to_details()

    ensure_json_safe(details)
    assert jsoncodec.loads(jsoncodec.dumps(details)) == details
    assert details["failed_stage"] == "quality"
    assert details["reason"] == "low_quality"
    assert [stage["stage"] for stage in details["stages"]] == ["integrity", "quality"]
    assert details["stages"][0]["passed"] is True
    assert details["stages"][1]["details"]["check"] == "uniformity"


def test_pipeline_stage_names_are_unique() -> None:
    with pytest.raises(InvalidComponentError, match="unique: quality"):
        ContentModerationPipeline([QualityStage(min_side_px=1), QualityStage(min_side_px=2)])


def test_pipeline_validates_its_stages() -> None:
    class SyncStage:
        name = "sync_stage"
        version = "1"

        def check(self, media: MediaFacts) -> StageVerdict:
            return StageVerdict.ok("sync")

    with pytest.raises(InvalidComponentError, match="async def check"):
        ContentModerationPipeline([SyncStage()])  # type: ignore[list-item]
    with pytest.raises(InvalidComponentError, match="name"):
        ContentModerationPipeline([RecordingStage("Bad Name", StageVerdict.ok("x"))])


async def test_a_stage_must_return_a_verdict() -> None:
    stage = RecordingStage("broken", StageVerdict.ok("x"))
    stage.verdict = {"passed": True}  # type: ignore[assignment]

    with pytest.raises(InvalidComponentError, match="StageVerdict"):
        await ContentModerationPipeline([stage]).check(media_facts())


async def test_a_stage_outage_propagates_to_the_rule() -> None:
    class RemoteStage:
        name = "remote_nsfw"
        version = "1"

        async def check(self, media: MediaFacts) -> StageVerdict:
            msg = "NSFW service unavailable"
            raise RuleUnavailableError(msg, status_code=503)

    with pytest.raises(RuleUnavailableError, match="HTTP 503"):
        await ContentModerationPipeline([RemoteStage()]).check(media_facts())


# --- Default pipeline on synthetic photos ----------------------------------------------------


async def test_default_pipeline_accepts_a_photo_and_rejects_bad_ones(settings: Settings) -> None:
    pipeline = build_moderation_pipeline(settings)

    good = await pipeline.check(media_facts(noise_image(800, 600)))
    tiny = await pipeline.check(media_facts(noise_image(200, 150)))
    blank = await pipeline.check(media_facts(uniform_image(800, 600)))
    gif = await pipeline.check(media_facts(content_type="image/gif"))

    assert pipeline.stage_names == ("integrity", "quality")
    assert good.passed
    assert (tiny.failed_stage, tiny.reason) == ("quality", LOW_QUALITY)
    assert (blank.failed_stage, blank.reason) == ("quality", LOW_QUALITY)
    assert (gif.failed_stage, gif.reason) == ("integrity", LOW_QUALITY)
    assert [report.stage for report in gif.reports] == ["integrity"]


async def test_default_pipeline_uses_the_media_minimum_side(settings: Settings) -> None:
    pipeline = build_moderation_pipeline(_with_media(settings, min_image_side_px=700))

    result = await pipeline.check(media_facts(noise_image(800, 600)))

    assert (result.failed_stage, result.reason) == ("quality", LOW_QUALITY)


# --- Loading ---------------------------------------------------------------------------------


def test_stages_load_by_name_in_the_configured_order(settings: Settings) -> None:
    stages = load_moderation_stages(_with_stages(settings, ["quality", "integrity"]))

    assert [type(stage) for stage in stages] == [QualityStage, IntegrityStage]
    assert load_moderation_stages(_with_stages(settings, [])) == ()


@pytest.mark.parametrize("spec", ["nsfw", "Integrity", "quality ", "pkg.mod"])
def test_unknown_stage_names_are_refused(settings: Settings, spec: str) -> None:
    with pytest.raises(PluginLoadError, match="unknown moderation stage"):
        load_moderation_stage(spec, settings)


def test_duplicate_configured_stages_are_refused(settings: Settings) -> None:
    with pytest.raises(PluginLoadError, match="unique: integrity"):
        build_moderation_pipeline(_with_stages(settings, ["integrity", "quality", "integrity"]))


def test_stage_identities_are_stable() -> None:
    assert (IntegrityStage.name, IntegrityStage.version) == ("integrity", "1")
    assert (QualityStage.name, QualityStage.version) == ("quality", "1")
    assert dict(moderation.BUILTIN_STAGES).keys() == {"integrity", "quality"}
    assert dataclasses.is_dataclass(StageVerdict)
