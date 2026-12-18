"""Request validation and response shape of the observations API schemas."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.enums import ContentVisibility, LocationVisibility
from app.core.orm import SENSITIVE_COLUMN_NAMES
from app.core.schemas import PublicSchema
from app.modules.observations.schemas import (
    NOTE_MAX_LENGTH,
    ObservationCreate,
    ObservationLocationOut,
    ObservationOut,
    normalize_note,
)


def _body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "media_id": str(uuid.uuid4()),
        "latitude": 38.6101,
        "longitude": 27.4512,
        "location_source": "exif",
        "observed_at": "2026-04-12T09:30:00+03:00",
    }
    body.update(overrides)
    return body


# --- normalize_note -------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("", None),
        ("  \n\t ", None),
        ("  Kayalık yamaç  ", "Kayalık yamaç"),  # noqa: RUF001 - Turkish dotless i
        ("ilk\r\nikinci\rüçüncü", "ilk\nikinci\nüçüncü"),
        ("sütun\tdeğer", "sütun\tdeğer"),
        ("cafe\u0301", "café"),
    ],
)
def test_notes_are_normalised(raw: str | None, expected: str | None) -> None:
    assert normalize_note(raw) == expected


@pytest.mark.parametrize("raw", ["nul\x00byte", "bell\x07", "escape\x1b[31m", "c1\x85control"])
def test_control_characters_are_rejected(raw: str) -> None:
    with pytest.raises(ValueError, match="control characters"):
        normalize_note(raw)


@pytest.mark.parametrize(
    "raw",
    [
        "spoof\u202eexe",
        "iso\u2066x",
        "word\u2060joiner",
        "invisible\u2061times",
        "invisible\u2064plus",
        "bom\ufeffinside",
        "Spil Da\u011f\u0131\ufff9 gizli \ufffaek\ufffb",
    ],
)
def test_directional_and_invisible_formatting_characters_are_rejected(raw: str) -> None:
    """The rule of every text shown to other users (``app.core.text.normalize_user_text``)."""
    with pytest.raises(ValueError, match="formatting characters"):
        normalize_note(raw)

    with pytest.raises(ValidationError) as excinfo:
        ObservationCreate.model_validate(_body(note=raw))
    assert [error["loc"] for error in excinfo.value.errors()] == [("note",)]


def test_runs_of_blank_lines_collapse_to_two() -> None:
    assert normalize_note("ilk\n\n\n\n\nikinci") == "ilk\n\n\nikinci"


def test_the_note_length_is_counted_after_normalisation() -> None:
    assert normalize_note("a" * NOTE_MAX_LENGTH + "   ") == "a" * NOTE_MAX_LENGTH
    # Two code points (e + combining accent) that NFC turns into one character.
    assert normalize_note("e\u0301" * NOTE_MAX_LENGTH) == "é" * NOTE_MAX_LENGTH
    with pytest.raises(ValueError, match="at most"):
        normalize_note("a" * (NOTE_MAX_LENGTH + 1))


# --- ObservationCreate ----------------------------------------------------------


def test_a_minimal_body_gets_the_defaults() -> None:
    body = ObservationCreate.model_validate(_body())

    assert body.visibility is ContentVisibility.PUBLIC
    assert body.location_visibility is None
    assert body.altitude_m is None
    assert body.category_code is None
    assert body.suggested_species_id is None
    assert body.note is None
    assert body.observed_at.utcoffset() is not None


@pytest.mark.parametrize(
    "overrides",
    [
        {"latitude": 90.0, "longitude": 180.0},
        {"latitude": -90.0, "longitude": -180.0},
        {"altitude_m": -11_000.0, "coordinate_uncertainty_m": 0.0},
        {"altitude_m": 9_000.0, "coordinate_uncertainty_m": 100_000.0},
        {"location_visibility": "hidden", "visibility": "private"},
    ],
)
def test_boundary_values_are_accepted(overrides: dict[str, Any]) -> None:
    ObservationCreate.model_validate(_body(**overrides))


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"latitude": 90.000001}, "latitude"),
        ({"longitude": 180.5}, "longitude"),
        ({"latitude": float("nan")}, "latitude"),
        ({"longitude": float("inf")}, "longitude"),
        ({"altitude_m": float("-inf")}, "altitude_m"),
        ({"altitude_m": 9_000.5}, "altitude_m"),
        ({"coordinate_uncertainty_m": -0.1}, "coordinate_uncertainty_m"),
        ({"observed_at": "2026-04-12T09:30:00"}, "observed_at"),
        ({"category_code": ""}, "category_code"),
        ({"category_code": "c" * 33}, "category_code"),
        ({"note": "n" * (4 * NOTE_MAX_LENGTH + 1)}, "note"),
        ({"location_source": "gps"}, "location_source"),
        ({"altitude": 100.0}, "altitude"),
        ({"raw_location": "POINT(27 38)"}, "raw_location"),
    ],
)
def test_invalid_bodies_are_rejected(overrides: dict[str, Any], field: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        ObservationCreate.model_validate(_body(**overrides))

    assert any(error["loc"][-1] == field for error in excinfo.value.errors())


def test_coordinates_are_required() -> None:
    body = _body()
    del body["latitude"]

    with pytest.raises(ValidationError):
        ObservationCreate.model_validate(body)


# --- Responses ------------------------------------------------------------------


def test_response_models_are_public_schemas_without_sensitive_fields() -> None:
    for model in (ObservationOut, ObservationLocationOut):
        assert issubclass(model, PublicSchema)
        assert not set(model.model_fields) & SENSITIVE_COLUMN_NAMES
    assert "public_altitude_m" in ObservationLocationOut.model_fields
    schema = str(ObservationOut.model_json_schema())
    for name in SENSITIVE_COLUMN_NAMES:
        assert f"'{name}'" not in schema


def test_the_location_of_a_hidden_observation_serialises_without_coordinates() -> None:
    location = ObservationLocationOut(
        visibility=LocationVisibility.HIDDEN,
        latitude=None,
        longitude=None,
        public_altitude_m=None,
        cell=None,
    )

    assert location.model_dump(mode="json") == {
        "visibility": "hidden",
        "latitude": None,
        "longitude": None,
        "public_altitude_m": None,
        "cell": None,
    }
