"""Guarantees of ``tests.factories.verification``: privacy-safe test points, scripted doubles."""

from __future__ import annotations

import h3
import pytest
from shapely import wkt
from shapely.geometry import Point

from app.modules.observations.verification.classifier import (
    ClassifierUnavailableError,
    validate_classifier,
)
from app.modules.observations.verification.external import validate_external_reference
from app.modules.observations.verification.moderation import StageVerdict, validate_stage
from app.modules.observations.verification.rules import Prediction
from tests.factories.species import MANISA_HABITAT_WKT
from tests.factories.verification import (
    ANKARA_POINT,
    NEAR_POINT,
    SPIL_POINT,
    ScriptedClassifier,
    ScriptedExternalReference,
    ScriptedStage,
    TestPoint,
    matched_reference,
)
from tests.privacy import check_test_point
from tests.unit.observations.verification.helpers import media_facts, species_brief

POINTS = [SPIL_POINT, NEAR_POINT, ANKARA_POINT]


@pytest.mark.parametrize("point", POINTS, ids=["spil", "near", "ankara"])
def test_test_points_are_far_from_every_cell_centre_they_may_be_shown_as(point: TestPoint) -> None:
    check_test_point(point.latitude, point.longitude)
    centre = h3.cell_to_latlng(h3.latlng_to_cell(point.latitude, point.longitude, 7))
    assert abs(centre[0] - point.latitude) > 0.002
    assert abs(centre[1] - point.longitude) > 0.002


def test_test_points_lie_where_the_scenarios_need_them() -> None:
    habitat = wkt.loads(MANISA_HABITAT_WKT)

    assert habitat.covers(Point(SPIL_POINT.longitude, SPIL_POINT.latitude))
    assert not habitat.covers(Point(NEAR_POINT.longitude, NEAR_POINT.latitude))
    assert not habitat.covers(Point(ANKARA_POINT.longitude, ANKARA_POINT.latitude))


async def test_the_scripted_classifier_plays_back_and_repeats_its_last_answer() -> None:
    prediction = Prediction(None, "Anemone coronaria", 0.9)
    classifier = ScriptedClassifier(ClassifierUnavailableError("down"), [prediction])
    media = media_facts()

    assert validate_classifier(classifier) is classifier
    with pytest.raises(ClassifierUnavailableError):
        await classifier.predict(media, category_code=None, suggested_species_id=None, top_k=5)
    for _ in range(2):
        predictions = await classifier.predict(
            media, category_code="flower", suggested_species_id=None, top_k=3
        )
        assert predictions == [prediction]
    assert classifier.calls == 3
    assert classifier.requests[-1]["top_k"] == 3


async def test_the_scripted_reference_and_stage_record_their_calls() -> None:
    reference = ScriptedExternalReference(matched_reference(0.8))
    stage = ScriptedStage("nsfw", StageVerdict.ok("clean"))

    assert validate_external_reference(reference) is reference
    assert validate_stage(stage) is stage
    result = await reference.lookup(species_brief(), cell=1234)
    assert (result.matched, result.score, reference.cells) == (True, 0.8, [1234])
    assert (await stage.check(media_facts())).passed
    assert (reference.calls, stage.calls) == (1, 1)


def test_a_script_needs_an_answer() -> None:
    with pytest.raises(ValueError, match="at least one answer"):
        ScriptedClassifier()
