"""Species encyclopedia schemas: API responses and the service input model.

Responses (:class:`~app.core.schemas.PublicSchema`) never contain the habitat
polygon: the API reports ``has_habitat_range`` only, so a range map cannot be
used to locate the populations of a sensitive species. Reference images are
public URLs of objects in the public bucket.

:class:`SpeciesCreate` is the input of
:func:`app.modules.species.service.create_species` (tests, and later the seed
and the curation tools); no Phase 2 endpoint accepts it.
"""

from __future__ import annotations

import math
import unicodedata
import uuid
from typing import Annotated, Any, Final

import shapely
import shapely.wkt
from pydantic import Field, field_validator
from shapely.errors import ShapelyError
from shapely.geometry import MultiPolygon, Polygon

from app.core.schemas import PublicSchema, RequestSchema
from app.modules.species.enums import EntityKind, IucnStatus, TaxonRank

MAX_HABITAT_WKT_LENGTH: Final = 5_000_000
MAX_LONGITUDE: Final = 180.0
MAX_LATITUDE: Final = 90.0
MONTHS: Final = frozenset(range(1, 13))


class InvalidHabitatError(ValueError):
    """The habitat text is not a valid WGS84 (multi)polygon in WKT."""


def collapse_whitespace(text: str) -> str:
    """NFC normalised ``text`` with runs of whitespace replaced by one space, stripped."""
    return " ".join(unicodedata.normalize("NFC", text).split())


def parse_habitat_wkt(text: str) -> MultiPolygon:
    """Parse a habitat range (WKT ``POLYGON`` or ``MULTIPOLYGON``, lon/lat WGS84).

    Returns a 2D :class:`~shapely.geometry.MultiPolygon` (a polygon becomes a
    one-member multipolygon, Z/M ordinates are dropped). Raises
    :class:`InvalidHabitatError` for unparsable text, other geometry types,
    empty or invalid (e.g. self-intersecting) polygons and coordinates outside
    the WGS84 range. Messages never quote the input.
    """
    if len(text) > MAX_HABITAT_WKT_LENGTH:
        msg = f"the habitat WKT is longer than {MAX_HABITAT_WKT_LENGTH} characters"
        raise InvalidHabitatError(msg)
    try:
        geometry = shapely.wkt.loads(text)
    except (ShapelyError, ValueError, TypeError):
        msg = "the habitat is not valid WKT"
        raise InvalidHabitatError(msg) from None
    if not isinstance(geometry, Polygon | MultiPolygon):
        msg = "the habitat must be a POLYGON or MULTIPOLYGON"
        raise InvalidHabitatError(msg)
    geometry = shapely.force_2d(geometry)
    if geometry.is_empty:
        msg = "the habitat polygon is empty"
        raise InvalidHabitatError(msg)
    in_range = all(
        math.isfinite(longitude)
        and math.isfinite(latitude)
        and abs(longitude) <= MAX_LONGITUDE
        and abs(latitude) <= MAX_LATITUDE
        for longitude, latitude in shapely.get_coordinates(geometry).tolist()
    )
    if not in_range:
        msg = "the habitat coordinates must be WGS84 longitude/latitude degrees"
        raise InvalidHabitatError(msg)
    if not geometry.is_valid:
        msg = "the habitat polygon is not valid (e.g. it intersects itself)"
        raise InvalidHabitatError(msg)
    return geometry if isinstance(geometry, MultiPolygon) else MultiPolygon([geometry])


# --- Service input ---------------------------------------------------------------------------

_Name = Annotated[str, Field(min_length=1, max_length=255)]
_Taxon = Annotated[str, Field(min_length=1, max_length=128)]


class SpeciesCreate(RequestSchema):
    """A new encyclopedia entry.

    Names are NFC normalised with whitespace collapsed; blank optional texts
    become ``None``. ``habitat_wkt`` is the range as WKT (see
    :func:`parse_habitat_wkt`); ``active_months`` are deduplicated and sorted.
    """

    scientific_name: _Name
    common_name_tr: _Name | None = None
    common_name_en: _Name | None = None
    category_code: str = Field(min_length=1, max_length=32)
    taxon_rank: TaxonRank | None = None
    kingdom: _Taxon | None = None
    phylum: _Taxon | None = None
    class_name: _Taxon | None = None
    order_name: _Taxon | None = None
    family: _Taxon | None = None
    genus: _Taxon | None = None
    description: str | None = Field(default=None, max_length=20_000)
    is_endemic: bool = False
    is_protected: bool = False
    iucn_status: IucnStatus | None = None
    endemic_region: str | None = Field(default=None, max_length=128)
    habitat_wkt: str | None = None
    active_months: list[int] | None = Field(default=None, min_length=1, max_length=12)
    rarity_score: float = Field(default=0.0, ge=0.0, le=1.0, allow_inf_nan=False)
    external_refs: dict[str, str | int] = Field(default_factory=dict)
    is_active: bool = True
    created_by_id: uuid.UUID | None = None

    @field_validator(
        "scientific_name",
        "common_name_tr",
        "common_name_en",
        "kingdom",
        "phylum",
        "class_name",
        "order_name",
        "family",
        "genus",
        "endemic_region",
        mode="before",
    )
    @classmethod
    def _normalise_name(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        collapsed = collapse_whitespace(value)
        return collapsed or None

    @field_validator("description", mode="before")
    @classmethod
    def _normalise_description(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        stripped = unicodedata.normalize("NFC", value).strip()
        return stripped or None

    @field_validator("category_code")
    @classmethod
    def _normalise_category(cls, value: str) -> str:
        return value.strip()

    @field_validator("habitat_wkt")
    @classmethod
    def _check_habitat(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                parse_habitat_wkt(value)
            except InvalidHabitatError as exc:
                raise ValueError(str(exc)) from None
        return value

    @field_validator("active_months")
    @classmethod
    def _check_months(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return None
        if not set(value) <= MONTHS:
            msg = "active months must be within 1..12"
            raise ValueError(msg)
        return sorted(set(value))

    @field_validator("external_refs")
    @classmethod
    def _check_external_refs(cls, value: dict[str, str | int]) -> dict[str, str | int]:
        for key in value:
            if not key or len(key) > 64 or key != key.strip():
                msg = "external reference names must be 1..64 characters without padding"
                raise ValueError(msg)
        return value


# --- API responses ---------------------------------------------------------------------------


class CategoryOut(PublicSchema):
    """A photo category offered at upload (plant, flower, tree, animal, ...)."""

    code: str
    name_tr: str
    name_en: str
    kind: EntityKind
    icon_url: str | None


class CategoryList(PublicSchema):
    """Every active category, in display order."""

    items: list[CategoryOut]


class ReferenceImageOut(PublicSchema):
    """A curated reference image of an encyclopedia entry (public URL + attribution)."""

    id: uuid.UUID
    url: str
    license: str | None
    attribution: str | None
    source_url: str | None
    is_primary: bool


class SpeciesSummary(PublicSchema):
    """An encyclopedia entry in a listing or search result."""

    id: uuid.UUID
    scientific_name: str
    common_name_tr: str | None
    common_name_en: str | None
    category_code: str
    is_endemic: bool
    is_protected: bool
    iucn_status: IucnStatus | None
    is_location_sensitive: bool
    has_habitat_range: bool
    cover_image_url: str | None


class SpeciesDetail(SpeciesSummary):
    """One encyclopedia entry. The habitat range itself is never returned."""

    taxon_rank: TaxonRank | None
    kingdom: str | None
    phylum: str | None
    class_name: str | None
    order_name: str | None
    family: str | None
    genus: str | None
    description: str | None
    endemic_region: str | None
    active_months: list[int] | None
    rarity_score: float
    external_refs: dict[str, Any]
    images: list[ReferenceImageOut]
