"""The schema-level privacy guard (PublicSchema) and the request base class."""

from __future__ import annotations

from typing import Annotated, Any, Generic, TypeVar

import pytest
from geoalchemy2 import Geometry, WKBElement, WKTElement
from pydantic import AliasChoices, AliasPath, BaseModel, ConfigDict, Field, computed_field
from pydantic import ValidationError as PydanticValidationError
from shapely.geometry import Point

from app import model_registry
from app.core.orm import SENSITIVE_COLUMN_NAMES, iter_sensitive_columns
from app.core.schemas import PublicSchema, RequestSchema

T = TypeVar("T")


def test_sensitive_names_match_the_sensitive_columns_of_the_models() -> None:
    assert {column.name for column in iter_sensitive_columns(model_registry.metadata)} == (
        SENSITIVE_COLUMN_NAMES
    )
    expected = {"raw_location", "altitude_m", "exif"}
    assert expected == SENSITIVE_COLUMN_NAMES


def test_public_schema_reads_attributes_and_allows_public_altitude() -> None:
    class Location(PublicSchema):
        public_altitude_m: float | None
        latitude: float | None

    class Row:
        public_altitude_m = 12.5
        latitude = 38.6
        altitude_m = 1234.0  # never read: not a declared field

    dumped = Location.model_validate(Row()).model_dump()

    assert dumped == {"public_altitude_m": 12.5, "latitude": 38.6}


@pytest.mark.parametrize("name", sorted(SENSITIVE_COLUMN_NAMES))
def test_sensitive_field_names_are_rejected(name: str) -> None:
    with pytest.raises(TypeError, match=name):
        type(name.title(), (PublicSchema,), {"__annotations__": {name: "float | None"}})


@pytest.mark.parametrize(
    "field",
    [
        Field(alias="raw_location"),
        Field(serialization_alias="exif"),
        Field(validation_alias="altitude_m"),
        Field(validation_alias=AliasChoices("alt", "altitude_m")),
        Field(validation_alias=AliasPath("location", "raw_location")),
    ],
)
def test_sensitive_aliases_are_rejected(field: Any) -> None:
    with pytest.raises(TypeError, match=r"sensitive|location-revealing"):

        class Aliased(PublicSchema):
            value: str | None = field


def test_sensitive_computed_fields_are_rejected() -> None:
    with pytest.raises(TypeError, match="exif"):

        class Computed(PublicSchema):
            width: int

            @computed_field  # type: ignore[prop-decorator]
            @property
            def exif(self) -> dict[str, str]:
                return {}


def test_sensitive_names_in_nested_plain_models_are_rejected() -> None:
    class Inner(BaseModel):
        altitude_m: float

    with pytest.raises(TypeError, match=r"Inner\.altitude_m"):

        class Outer(PublicSchema):
            inner: list[Inner] | None


@pytest.mark.parametrize(
    "annotation",
    [
        WKBElement,
        WKTElement,
        WKBElement | None,
        list[WKBElement],
        dict[str, WKTElement],
        Annotated[WKBElement, "meta"],
        Point,
        Geometry,
    ],
)
def test_geometry_annotations_are_rejected(annotation: Any) -> None:
    with pytest.raises(TypeError, match="geometry type"):
        type(
            "Spatial",
            (PublicSchema,),
            {
                "__annotations__": {"where": annotation},
                "model_config": ConfigDict(arbitrary_types_allowed=True),
            },
        )


def test_forward_references_are_checked_once_resolved() -> None:
    class Late(PublicSchema):
        child: Child | None = None

    class Child(BaseModel):
        exif: dict[str, str]

    with pytest.raises(TypeError, match=r"Child\.exif"):
        Late.model_rebuild(_types_namespace={"Child": Child})


def test_generic_pages_check_their_items() -> None:
    class Page(PublicSchema, Generic[T]):
        items: list[T]

    class Safe(PublicSchema):
        id: int

    class Leaky(BaseModel):
        raw_location: str

    assert Page[Safe](items=[Safe(id=1)]).model_dump() == {"items": [{"id": 1}]}
    with pytest.raises(TypeError, match="raw_location"):
        Page[Leaky]


def test_request_schema_rejects_unknown_fields_and_may_carry_altitude() -> None:
    class Create(RequestSchema):
        latitude: float
        altitude_m: float | None = None

    assert Create(latitude=1.0, altitude_m=2.0).altitude_m == 2.0
    with pytest.raises(PydanticValidationError):
        Create.model_validate({"latitude": 1.0, "raw_location": "POINT(1 2)"})
