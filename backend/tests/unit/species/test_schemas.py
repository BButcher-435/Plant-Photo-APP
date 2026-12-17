"""Species input validation (habitat WKT, SpeciesCreate) and the response schemas."""

from __future__ import annotations

import pytest
from pydantic import ValidationError as PydanticValidationError
from shapely.geometry import MultiPolygon

from app.core.schemas import PublicSchema
from app.modules.species.enums import IucnStatus
from app.modules.species.schemas import (
    MAX_HABITAT_WKT_LENGTH,
    CategoryList,
    CategoryOut,
    InvalidHabitatError,
    ReferenceImageOut,
    SpeciesCreate,
    SpeciesDetail,
    SpeciesSummary,
    collapse_whitespace,
    parse_habitat_wkt,
)

SPIL_POLYGON = "POLYGON((27.20 38.45, 27.80 38.45, 27.80 38.80, 27.20 38.80, 27.20 38.45))"


# --- Habitat WKT ------------------------------------------------------------------------------


def test_a_polygon_becomes_a_one_member_multipolygon() -> None:
    habitat = parse_habitat_wkt(SPIL_POLYGON)

    assert isinstance(habitat, MultiPolygon)
    assert len(habitat.geoms) == 1
    assert habitat.bounds == pytest.approx((27.20, 38.45, 27.80, 38.80))


def test_a_multipolygon_is_kept_and_z_ordinates_are_dropped() -> None:
    habitat = parse_habitat_wkt(
        "MULTIPOLYGON Z (((27 38 100, 28 38 100, 28 39 100, 27 38 100)),"
        "((30 40 5, 31 40 5, 31 41 5, 30 40 5)))"
    )

    assert len(habitat.geoms) == 2
    assert not habitat.has_z


def test_full_coordinate_precision_is_kept() -> None:
    habitat = parse_habitat_wkt(
        "POLYGON((27.123456789 38.1, 28 38.1, 28 39.987654321, 27.123456789 38.1))"
    )

    assert habitat.bounds[0] == 27.123456789
    assert habitat.bounds[3] == 39.987654321


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("POLYGON((27 38, 28 38", "not valid WKT"),
        ("this is not wkt", "not valid WKT"),
        ("POINT(27 38)", "POLYGON or MULTIPOLYGON"),
        ("LINESTRING(27 38, 28 39)", "POLYGON or MULTIPOLYGON"),
        ("POLYGON EMPTY", "empty"),
        ("POLYGON((0 0, 1 1, 1 0, 0 1, 0 0))", "not valid"),
        ("POLYGON((179 10, 181 10, 181 11, 179 10))", "WGS84"),
        ("POLYGON((10 89, 11 89, 11 91, 10 89))", "WGS84"),
        ("POLYGON((10 10, 11 10, 11 nan, 10 10))", "WGS84"),
    ],
)
# shapely (numpy) warns about the NaN ordinate while parsing it.
@pytest.mark.filterwarnings("ignore:invalid value encountered:RuntimeWarning")
def test_invalid_habitats_are_rejected_without_quoting_the_input(text: str, message: str) -> None:
    with pytest.raises(InvalidHabitatError, match=message) as caught:
        parse_habitat_wkt(text)

    assert text not in str(caught.value)
    assert "27" not in str(caught.value)


def test_oversized_habitat_text_is_rejected_before_parsing() -> None:
    with pytest.raises(InvalidHabitatError, match="longer than"):
        parse_habitat_wkt("P" * (MAX_HABITAT_WKT_LENGTH + 1))


def test_collapse_whitespace_normalises_to_nfc() -> None:
    decomposed = "Cig" + chr(0x306) + "dem  \t lale "  # g + combining breve

    assert collapse_whitespace(decomposed) == "Ciğdem lale"


# --- SpeciesCreate ------------------------------------------------------------------------------


def test_species_create_normalises_its_texts_and_months() -> None:
    data = SpeciesCreate(
        scientific_name="  Anemone \n coronaria ",
        common_name_tr="  Anemon   lalesi ",
        common_name_en="   ",
        category_code=" flower ",
        kingdom="",
        description="  Endemik; Spil Dağ çevresi.  ",
        active_months=[5, 2, 3, 3, 4],
        iucn_status="VU",
        habitat_wkt=SPIL_POLYGON,
    )

    assert data.scientific_name == "Anemone coronaria"
    assert data.common_name_tr == "Anemon lalesi"
    assert data.common_name_en is None
    assert data.kingdom is None
    assert data.category_code == "flower"
    assert data.description == "Endemik; Spil Dağ çevresi."
    assert data.active_months == [2, 3, 4, 5]
    assert data.iucn_status is IucnStatus.VULNERABLE
    assert data.habitat_wkt == SPIL_POLYGON


@pytest.mark.parametrize(
    "changes",
    [
        {"scientific_name": "   "},
        {"scientific_name": "x" * 256},
        {"category_code": ""},
        {"active_months": []},
        {"active_months": [0, 3]},
        {"active_months": [13]},
        {"rarity_score": 1.5},
        {"rarity_score": float("nan")},
        {"iucn_status": "XX"},
        {"habitat_wkt": "POINT(27 38)"},
        {"external_refs": {" gbif_key": 1}},
        {"external_refs": {"": 1}},
        {"unknown_field": True},
    ],
)
def test_species_create_rejects_invalid_input(changes: dict[str, object]) -> None:
    values: dict[str, object] = {"scientific_name": "Anemone coronaria", "category_code": "flower"}
    values.update(changes)

    with pytest.raises(PydanticValidationError):
        SpeciesCreate.model_validate(values)


def test_species_create_defaults() -> None:
    data = SpeciesCreate(scientific_name="Quercus coccifera", category_code="tree")

    assert data.is_endemic is False
    assert data.is_protected is False
    assert data.is_active is True
    assert data.rarity_score == 0.0
    assert data.external_refs == {}
    assert data.habitat_wkt is None
    assert data.active_months is None


# --- Responses ----------------------------------------------------------------------------------

RESPONSE_MODELS = (
    CategoryOut,
    CategoryList,
    ReferenceImageOut,
    SpeciesSummary,
    SpeciesDetail,
)


@pytest.mark.parametrize("model", RESPONSE_MODELS)
def test_responses_are_public_schemas_without_the_habitat_polygon(
    model: type[PublicSchema],
) -> None:
    assert issubclass(model, PublicSchema)
    assert not {name for name in model.model_fields if "polygon" in name or "wkt" in name}


def test_the_detail_reports_only_whether_a_range_exists() -> None:
    assert "has_habitat_range" in SpeciesSummary.model_fields
    assert "has_habitat_range" in SpeciesDetail.model_fields
    assert "habitat_polygon" not in SpeciesDetail.model_fields
    # Reference images expose a URL, never the media asset or object key.
    assert set(ReferenceImageOut.model_fields) == {
        "id",
        "url",
        "license",
        "attribution",
        "source_url",
        "is_primary",
    }
