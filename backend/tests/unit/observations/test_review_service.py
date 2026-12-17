"""Pure parts of the expert review service: scope SQL, log summaries, sanitising, location."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import ColumnElement
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Dialect

from app.core.config import GeoSettings
from app.core.enums import LocationVisibility
from app.modules.observations import review_service as service
from app.modules.observations.enums import StepOutcome, VerificationStep
from app.modules.observations.geo import (
    cell_center,
    cell_resolution,
    cell_to_str,
    generalize_location,
    latlng_to_cell,
    point_wkb,
)
from app.modules.observations.models import Observation, VerificationLog
from app.modules.observations.service import PublicLocation
from tests.privacy import assert_no_raw_location

SPIL = (38.6101, 27.4512, 1043.7)


_POSTGRES: Callable[[], Dialect] = postgresql.dialect


def _sql(clause: ColumnElement[bool]) -> str:
    return str(clause.compile(dialect=_POSTGRES(), compile_kwargs={"literal_binds": True}))


def _log(
    step: VerificationStep,
    *,
    attempt: int = 1,
    seq: int = 0,
    outcome: StepOutcome = StepOutcome.PASSED,
    details: dict[str, Any] | None = None,
    score: float | None = None,
    explanation: str | None = "text",
) -> VerificationLog:
    return VerificationLog(
        observation_id=uuid.uuid4(),
        attempt=attempt,
        seq=seq,
        step=step,
        rule_name=step.value,
        rule_version="1",
        outcome=outcome,
        score=score,
        explanation=explanation,
        details=details or {},
    )


def _observation(
    *,
    requested: LocationVisibility = LocationVisibility.EXACT,
    sensitive: bool = True,
    species_id: uuid.UUID | None = None,
) -> Observation:
    latitude, longitude, altitude = SPIL
    location = generalize_location(
        latitude=latitude,
        longitude=longitude,
        altitude_m=altitude,
        requested=requested,
        is_sensitive=sensitive,
        geo=GeoSettings(),
    )
    public = (
        point_wkb(location.public_latitude, location.public_longitude)
        if location.public_latitude is not None and location.public_longitude is not None
        else None
    )
    return Observation(
        id=uuid.uuid4(),
        species_id=species_id,
        is_location_sensitive=sensitive,
        requested_location_visibility=requested,
        location_visibility=location.location_visibility,
        generalized_grid_id=location.grid_id,
        grid_resolution=location.grid_resolution,
        public_location=public,
        public_altitude_m=location.public_altitude_m,
    )


# --- Scope ----------------------------------------------------------------------


def test_the_scope_of_an_expert_without_specialties_is_uncategorised_only() -> None:
    user_id = uuid.uuid4()
    sql = _sql(service.scope_condition(service.ReviewScope(user_id, frozenset())))

    assert "observations.status = 'expert_review'" in sql
    assert "observations.deleted_at IS NULL" in sql
    assert "observations.category_code IS NULL" in sql
    assert " IN " not in sql
    assert f"observations.user_id != '{user_id}'" in sql


def test_the_scope_of_a_specialist_adds_their_categories() -> None:
    scope = service.ReviewScope(uuid.uuid4(), frozenset({"tree", "flower"}))

    sql = _sql(service.scope_condition(scope))
    including_own = _sql(service.scope_condition(scope, include_own=True))

    assert (
        "(observations.category_code IS NULL OR observations.category_code IN ('flower', 'tree'))"
        in sql
    )
    assert "user_id" in sql
    assert "user_id" not in including_own


# --- Sanitising -----------------------------------------------------------------


def test_sanitising_drops_position_keys_at_any_depth_and_any_case() -> None:
    details = {
        "Latitude": 1.5,
        "LON": 2.5,
        "raw_location": "POINT(1 2)",
        "exif": {"gps": 1},
        "keep": {"cell": "abc", "h3": "def", "grid_id": 1, "nested": [{"wkt": "x", "n": 1}]},
        "ok": [1, 2.5, True, None, "text"],
    }

    assert service.sanitize_details(details) == {
        "keep": {"nested": [{"n": 1}]},
        "ok": [1, 2.5, True, None, "text"],
    }


def test_sanitising_hides_originals_and_non_json_values() -> None:
    details = {
        "path": "ingested/observation/u/x.jpg",
        "upload": ["uploads/a/b.jpg", "fine"],
        "uploads/key": 1,
        "nan": float("nan"),
        "inf": float("inf"),
        "object": object(),
        "tuple": (1, 2),
    }

    assert service.sanitize_details(details) == {
        "path": None,
        "upload": [None, "fine"],
        "nan": None,
        "inf": None,
        "object": None,
        "tuple": [1, 2],
    }


def test_sanitising_cuts_deep_nesting_and_tolerates_missing_details() -> None:
    deep: dict[str, Any] = {"leaf": 1}
    for _ in range(service.MAX_DETAILS_DEPTH + 5):
        deep = {"next": deep}

    cleaned = service.sanitize_details(deep)

    depth = 0
    current: Any = cleaned
    while isinstance(current, dict):
        current = current.get("next")
        depth += 1
    assert depth == service.MAX_DETAILS_DEPTH + 1
    assert service.sanitize_details(None) == {}


def test_sanitising_text_hides_originals_only() -> None:
    assert service.sanitize_text("no duplicate found") == "no duplicate found"
    assert service.sanitize_text("see ingested/x.jpg") is None
    assert service.sanitize_text(None) is None


# --- Summaries ------------------------------------------------------------------


def test_latest_results_take_the_last_non_error_row_of_each_step() -> None:
    first = _log(VerificationStep.VISUAL_RECOGNITION, attempt=1, seq=2)
    errored = _log(VerificationStep.VISUAL_RECOGNITION, attempt=2, seq=1, outcome=StepOutcome.ERROR)
    aggregate_1 = _log(VerificationStep.AGGREGATE, attempt=1, seq=5)
    aggregate_2 = _log(VerificationStep.AGGREGATE, attempt=2, seq=3)
    later_seq = _log(VerificationStep.HABITAT_MATCH, attempt=1, seq=4)
    earlier_seq = _log(VerificationStep.HABITAT_MATCH, attempt=1, seq=3)

    latest = service.latest_results(
        [aggregate_2, first, later_seq, errored, aggregate_1, earlier_seq]
    )

    assert latest == {
        VerificationStep.VISUAL_RECOGNITION: first,
        VerificationStep.AGGREGATE: aggregate_2,
        VerificationStep.HABITAT_MATCH: later_seq,
    }


@pytest.mark.parametrize(
    ("details", "expected"),
    [
        ({"reasons": ["conflict", "low_confidence"]}, ["conflict", "low_confidence"]),
        ({"reasons": ["ok", 3, "", None]}, ["ok"]),
        ({"reasons": "low_confidence"}, []),
        ({}, []),
    ],
)
def test_review_reasons(details: dict[str, Any], expected: list[str]) -> None:
    assert service.review_reasons(_log(VerificationStep.AGGREGATE, details=details)) == expected
    assert service.review_reasons(None) == []


def test_predictions_skip_malformed_entries() -> None:
    species_id = uuid.uuid4()
    log = _log(
        VerificationStep.VISUAL_RECOGNITION,
        details={
            "predictions": [
                {"species_id": str(species_id), "scientific_name": None, "confidence": 0.8},
                {"species_id": None, "scientific_name": "Anemone blanda", "confidence": 0.3},
                {"species_id": None, "scientific_name": None, "confidence": 0.2},
                {"species_id": "not-a-uuid", "scientific_name": "", "confidence": 0.2},
                {"species_id": str(species_id), "confidence": 1.5},
                {"species_id": str(species_id), "confidence": True},
                {"species_id": str(species_id), "confidence": "0.4"},
                "garbage",
            ]
        },
    )

    assert service.predictions_of(log) == [
        service.PredictionView(species_id, None, 0.8),
        service.PredictionView(None, "Anemone blanda", 0.3),
    ]
    assert service.predictions_of(None) == []
    assert service.predictions_of(_log(VerificationStep.VISUAL_RECOGNITION)) == []
    assert (
        service.predictions_of(
            _log(VerificationStep.VISUAL_RECOGNITION, details={"predictions": {"a": 1}})
        )
        == []
    )


def test_the_predicted_confidence_belongs_to_the_stored_prediction_only() -> None:
    species_id = uuid.uuid4()
    observation = Observation(predicted_species_id=species_id)
    matching = _log(
        VerificationStep.VISUAL_RECOGNITION,
        details={
            "predicted_species_id": str(species_id),
            "predictions": [{"species_id": str(species_id), "confidence": 0.7}],
        },
    )
    other = _log(
        VerificationStep.VISUAL_RECOGNITION,
        details={
            "predicted_species_id": str(uuid.uuid4()),
            "predictions": [{"species_id": str(species_id), "confidence": 0.7}],
        },
    )
    empty = _log(
        VerificationStep.VISUAL_RECOGNITION,
        details={"predicted_species_id": str(species_id), "predictions": []},
    )

    assert service.predicted_confidence(observation, matching) == pytest.approx(0.7)
    assert service.predicted_confidence(observation, other) is None
    assert service.predicted_confidence(observation, empty) is None
    assert service.predicted_confidence(observation, None) is None
    assert service.predicted_confidence(Observation(predicted_species_id=None), matching) is None


def test_the_habitat_summary_reads_whole_kilometres_defensively() -> None:
    species_id = uuid.uuid4()
    recorded = _log(
        VerificationStep.HABITAT_MATCH,
        outcome=StepOutcome.INCONCLUSIVE,
        score=0.4,
        details={
            "species_id": str(species_id),
            "inside": False,
            "distance_km": 30.4,
            "in_season": None,
        },
    )
    malformed = _log(
        VerificationStep.HABITAT_MATCH,
        details={"species_id": 5, "inside": "no", "distance_km": True, "in_season": "yes"},
        explanation="from uploads/x.jpg",
    )

    assert service.habitat_of(recorded) == service.HabitatView(
        StepOutcome.INCONCLUSIVE, 0.4, "text", species_id, False, 30, None
    )
    assert service.habitat_of(malformed) == service.HabitatView(
        StepOutcome.PASSED, None, None, None, None, None, None
    )
    assert service.habitat_of(None) is None


def test_the_external_reference_summary() -> None:
    log = _log(
        VerificationStep.EXTERNAL_REFERENCE,
        outcome=StepOutcome.INCONCLUSIVE,
        score=0.3,
        details={"source": "gbif", "matched": False, "reference": {"occurrences": 0}},
    )

    assert service.external_reference_of(log) == service.ExternalReferenceView(
        StepOutcome.INCONCLUSIVE, 0.3, "text", "gbif", False
    )
    blank = _log(VerificationStep.EXTERNAL_REFERENCE, details={"source": "", "matched": 1})
    assert service.external_reference_of(blank) == service.ExternalReferenceView(
        StepOutcome.PASSED, None, "text", None, None
    )
    assert service.external_reference_of(None) is None


# --- Location -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("requested", "sensitive", "with_species"),
    [
        (LocationVisibility.EXACT, True, True),
        (LocationVisibility.EXACT, False, False),
        (LocationVisibility.GENERALIZED, False, False),
        (LocationVisibility.HIDDEN, False, True),
    ],
)
def test_experts_see_only_the_res6_region_unless_identified_and_not_sensitive(
    requested: LocationVisibility, sensitive: bool, with_species: bool
) -> None:
    observation = _observation(
        requested=requested,
        sensitive=sensitive,
        species_id=uuid.uuid4() if with_species else None,
    )

    location = service.expert_location(observation)

    latitude, longitude, altitude = SPIL
    cell = latlng_to_cell(latitude, longitude, 6)
    assert service.shows_region_only(observation)
    assert location == service.ExpertRegion(cell_to_str(cell), 6, *cell_center(cell))
    assert cell_resolution(cell) == 6
    assert_no_raw_location(
        [location.cell, location.latitude, location.longitude],
        latitude=latitude,
        longitude=longitude,
        altitude_m=altitude,
    )


@pytest.mark.parametrize("requested", [LocationVisibility.EXACT, LocationVisibility.GENERALIZED])
def test_an_identified_non_sensitive_location_is_the_public_representation(
    requested: LocationVisibility,
) -> None:
    observation = _observation(requested=requested, sensitive=False, species_id=uuid.uuid4())

    location = service.expert_location(observation)

    assert not service.shows_region_only(observation)
    assert isinstance(location, PublicLocation)
    assert location.visibility is requested
    assert location.cell_resolution == 7
    assert location.cell == cell_to_str(observation.generalized_grid_id)
