"""The EXIF location consistency rule (contract 16.7; decision D90).

No EXIF point: skipped. Within ``verification.exif_location_tolerance_km``:
passed. Farther: failed with the review reason ``exif_location_mismatch``
(never a rejection, never a score). Details hold only the distance rounded
to 5 km and the tolerance; the point never appears in a ``repr()``.
"""

from __future__ import annotations

import dataclasses
from types import MappingProxyType
from typing import Any

import h3
import pytest
from pydantic import ValidationError

from app.core.config import Settings, VerificationSettings
from app.modules.media.enums import MediaPurpose
from app.modules.media.processing import ProcessedMedia, exif_gps_point
from app.modules.observations import review_service
from app.modules.observations.enums import StepOutcome, VerificationStep
from app.modules.observations.models import VerificationLog
from app.modules.observations.verification.builtin_rules import (
    DISTANCE_ROUNDING_KM,
    LOCATION_CONSISTENCY_RULE,
    REASON_EXIF_LOCATION_MISMATCH,
    LocationConsistencyRule,
    rounded_distance_km,
)
from app.modules.observations.verification.pipeline import media_facts as pipeline_media_facts
from app.modules.observations.verification.rules import OnError, validate_rule
from tests.unit.observations.verification.helpers import (
    RAW_LATITUDE,
    RAW_LONGITUDE,
    media_facts,
    noise_image,
    rule_context,
    unused_session,
)

# About 200 km east of the raw point (one degree of longitude is ~87 km at 38.6 N).
FAR_POINT = (RAW_LATITUDE, RAW_LONGITUDE + 2.3)
# About 11 km north of the raw point.
NEAR_POINT = (RAW_LATITUDE + 0.1, RAW_LONGITUDE)


def _verification(**overrides: Any) -> VerificationSettings:
    return VerificationSettings.model_validate(overrides)


async def _evaluate(point: tuple[float, float] | None, **settings: Any) -> Any:
    ctx = rule_context(_verification(**settings), media=media_facts(exif_point=point))
    return await LocationConsistencyRule().evaluate(ctx, unused_session())


def test_the_rule_is_a_valid_unweighted_habitat_step_rule(settings: Settings) -> None:
    rule = validate_rule(LocationConsistencyRule())

    assert rule.name == LOCATION_CONSISTENCY_RULE == "location_consistency"
    assert rule.step is VerificationStep.HABITAT_MATCH
    assert rule.on_error is OnError.SKIP
    assert LOCATION_CONSISTENCY_RULE not in settings.verification.weights


async def test_a_photo_without_gps_is_skipped() -> None:
    result = await _evaluate(None)

    assert (result.outcome, result.score, result.review_reasons) == (StepOutcome.SKIPPED, None, ())
    assert result.details == {"reason": "no_exif_location"}


async def test_a_photo_taken_near_the_submitted_point_passes() -> None:
    result = await _evaluate(NEAR_POINT)

    assert (result.outcome, result.score, result.review_reasons) == (StepOutcome.PASSED, None, ())
    assert result.details == {"distance_km": 10, "tolerance_km": 25.0}


async def test_a_photo_taken_far_away_asks_for_an_expert_and_never_rejects() -> None:
    result = await _evaluate(FAR_POINT)

    assert result.outcome is StepOutcome.FAILED
    assert result.score is None
    assert result.hard_failure is None
    assert result.review_reasons == (REASON_EXIF_LOCATION_MISMATCH,)
    assert result.details == {"distance_km": 200, "tolerance_km": 25.0}


async def test_the_tolerance_comes_from_the_settings() -> None:
    wide = await _evaluate(FAR_POINT, exif_location_tolerance_km=250)
    narrow = await _evaluate(NEAR_POINT, exif_location_tolerance_km=5)

    assert wide.outcome is StepOutcome.PASSED
    assert wide.details["tolerance_km"] == 250.0
    assert narrow.outcome is StepOutcome.FAILED
    assert narrow.review_reasons == (REASON_EXIF_LOCATION_MISMATCH,)


async def test_the_boundary_belongs_to_the_tolerance() -> None:
    distance = h3.great_circle_distance(NEAR_POINT, (RAW_LATITUDE, RAW_LONGITUDE), unit="km")

    inside = await _evaluate(NEAR_POINT, exif_location_tolerance_km=distance + 1e-6)
    outside = await _evaluate(NEAR_POINT, exif_location_tolerance_km=distance - 0.01)

    assert inside.outcome is StepOutcome.PASSED
    assert outside.outcome is StepOutcome.FAILED


@pytest.mark.parametrize(
    ("distance", "rounded"),
    [(0.0, 0), (2.4, 0), (2.6, 5), (11.1, 10), (12.6, 15), (199.0, 200), (202.4, 200)],
)
def test_distances_are_rounded_to_five_kilometres(distance: float, rounded: int) -> None:
    assert DISTANCE_ROUNDING_KM == 5
    assert rounded_distance_km(distance) == rounded


async def test_details_never_carry_a_coordinate() -> None:
    result = await _evaluate(FAR_POINT)

    for value in result.details.values():
        assert value not in {FAR_POINT[0], FAR_POINT[1], RAW_LATITUDE, RAW_LONGITUDE}
    assert set(result.details) == {"distance_km", "tolerance_km"}


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (None, None),
        ({}, None),
        ({"make": "Circuif"}, None),
        ({"gps": {"latitude": 0.0, "longitude": 0.0}}, None),
        ({"gps": {"latitude": 0, "longitude": 0, "altitude_m": 12.0}}, None),
        ({"gps": {"latitude": "38.5", "longitude": 27.4}}, None),
        ({"gps": {"latitude": float("nan"), "longitude": 27.4}}, None),
        ({"gps": "38.5,27.4"}, None),
        ({"gps": {"latitude": 38.61, "longitude": 27.45, "altitude_m": 900.0}}, (38.61, 27.45)),
        ({"gps": {"latitude": 0.0, "longitude": 27.45}}, (0.0, 27.45)),
    ],
)
def test_the_exif_point_comes_from_the_gps_block(
    fields: dict[str, Any] | None, expected: tuple[float, float] | None
) -> None:
    assert exif_gps_point(fields) == expected


def test_no_repr_shows_the_exif_point() -> None:
    point = (38.6101234, 27.4512345)
    facts = media_facts(exif_point=point)
    processed = ProcessedMedia(
        media_id=facts.media_id,
        purpose=MediaPurpose.OBSERVATION,
        content_type="image/jpeg",
        sha256=facts.sha256,
        phash=facts.phash,
        dhash=facts.dhash,
        width=facts.width,
        height=facts.height,
        embedding=(0.6, 0.8),
        embedding_model_version="test",
        image=noise_image(),
        variants=MappingProxyType({}),
        meets_min_size=True,
        exif_point=point,
    )
    ctx = rule_context(_verification(), media=facts)

    for text in (repr(facts), repr(processed), repr(ctx)):
        assert "38.61" not in text
        assert "27.45" not in text
    assert pipeline_media_facts(processed).exif_point == point
    assert dataclasses.replace(processed, exif_point=None).exif_point is None


@pytest.mark.parametrize("tolerance", [0, 0.5, 501, float("inf")])
def test_the_tolerance_setting_is_bounded(tolerance: float) -> None:
    with pytest.raises(ValidationError):
        _verification(exif_location_tolerance_km=tolerance)


def test_the_default_tolerance_is_25_km() -> None:
    assert VerificationSettings().exif_location_tolerance_km == 25.0


@pytest.mark.parametrize(
    ("outcome", "details", "expected"),
    [
        (StepOutcome.FAILED, {"distance_km": 200, "tolerance_km": 25.0}, 200),
        (StepOutcome.PASSED, {"distance_km": 5, "tolerance_km": 25.0}, 5),
        (StepOutcome.SKIPPED, {"reason": "no_exif_location"}, None),
        (StepOutcome.FAILED, {"distance_km": "far"}, None),
        (StepOutcome.FAILED, {"distance_km": True}, None),
        (StepOutcome.FAILED, {"distance_km": float("nan")}, None),
    ],
)
def test_the_expert_panel_reads_only_a_measured_distance(
    outcome: StepOutcome, details: dict[str, Any], expected: int | None
) -> None:
    log = VerificationLog(
        rule_name=LOCATION_CONSISTENCY_RULE,
        step=VerificationStep.HABITAT_MATCH,
        outcome=outcome,
        details=details,
    )

    assert review_service.exif_distance_of(log) == expected
    assert review_service.exif_distance_of(None) is None
