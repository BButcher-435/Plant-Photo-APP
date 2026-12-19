"""Request and response bodies of the observations API.

The create body (:class:`ObservationCreate`) carries the raw GPS position:
it is a :class:`~app.core.schemas.RequestSchema` and is never reused as a
response. Responses (:class:`ObservationOut`) are
:class:`~app.core.schemas.PublicSchema` models built from the *public*
representation only (``public_location``, ``public_altitude_m`` and the H3
cell of a non-hidden location): the raw point and the GPS altitude are never
returned, not even to the owner.
"""

from __future__ import annotations

import uuid
from typing import Final

from pydantic import AwareDatetime, Field, field_validator

from app.core.enums import ContentVisibility, LocationVisibility
from app.core.request_text import normalised
from app.core.schemas import PublicSchema, RequestSchema
from app.core.text import normalize_optional_text
from app.modules.auth.schemas import PublicUserOut
from app.modules.observations.enums import (
    LocationSource,
    ObservationStatus,
    RejectionReason,
    VerificationMethod,
)

NOTE_MAX_LENGTH: Final = 2000
CATEGORY_CODE_MAX_LENGTH: Final = 32
# Physical bounds of a GPS altitude on Earth (Challenger Deep to above Everest).
MIN_ALTITUDE_M: Final = -11_000.0
MAX_ALTITUDE_M: Final = 9_000.0
MAX_COORDINATE_UNCERTAINTY_M: Final = 100_000.0


def normalize_note(value: str | None) -> str | None:
    """:func:`app.core.text.normalize_optional_text` with at most :data:`NOTE_MAX_LENGTH`
    characters; blank becomes ``None``.

    Notes are shown to every viewer of the observation, so they follow the
    rule of every such text: NFC, line endings unified to ``\\n``, stripped,
    more than two blank lines in a row collapsed; control characters other
    than line breaks and tabs (NUL included, which PostgreSQL cannot store),
    bidirectional controls, invisible operators (U+2060..U+2064), the byte
    order mark and the interlinear annotation characters are rejected.
    """
    return normalize_optional_text(value, max_length=NOTE_MAX_LENGTH)


class ObservationCreate(RequestSchema):
    """Body of ``POST /observations``.

    ``location_visibility`` is the requested exposure of the location; when
    omitted, the user's default (``user_settings.location_precision``)
    applies. The platform may hide more than requested (sensitive species
    are always generalised), never less.
    """

    media_id: uuid.UUID = Field(description="An observation upload of the caller")
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False, description="WGS84 degrees")
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False, description="WGS84 degrees")
    altitude_m: float | None = Field(
        default=None,
        ge=MIN_ALTITUDE_M,
        le=MAX_ALTITUDE_M,
        allow_inf_nan=False,
        description="GPS altitude in metres (never shown unless the location is exact)",
    )
    coordinate_uncertainty_m: float | None = Field(
        default=None, ge=0, le=MAX_COORDINATE_UNCERTAINTY_M, allow_inf_nan=False
    )
    location_source: LocationSource
    observed_at: AwareDatetime = Field(
        description="When the photo was taken (with a UTC offset; at most 5 minutes ahead)"
    )
    category_code: str | None = Field(
        default=None, min_length=1, max_length=CATEGORY_CODE_MAX_LENGTH
    )
    suggested_species_id: uuid.UUID | None = None
    note: str | None = Field(
        default=None,
        max_length=NOTE_MAX_LENGTH,
        description=f"Free text, at most {NOTE_MAX_LENGTH} characters after normalisation",
    )
    visibility: ContentVisibility = ContentVisibility.PUBLIC
    location_visibility: LocationVisibility | None = None

    @field_validator("note", mode="before")
    @classmethod
    def _note(cls, value: object) -> object:
        return normalised(value, normalize_note, max_length=NOTE_MAX_LENGTH)


class ObservationVisibilityUpdate(RequestSchema):
    """Body of ``PATCH /observations/{observation_id}``: at least one field, none null.

    ``location_visibility`` is the requested exposure of the location; the
    platform may hide more than requested (sensitive species are always
    generalised), never less.
    """

    visibility: ContentVisibility | None = None
    location_visibility: LocationVisibility | None = None

    @field_validator("visibility", "location_visibility", mode="before")
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            msg = "the value may not be null"
            raise ValueError(msg)
        return value


class ObservationUserOut(PublicSchema):
    """The observer's public profile.

    ``null`` unless the observer is active and the caller may view the
    observer's profile (a private profile's username never sits next to its
    public observations).
    """

    id: uuid.UUID
    username: str
    display_name: str | None
    avatar_url: str | None


class ObservationSpeciesOut(PublicSchema):
    """An encyclopedia entry referenced by an observation.

    ``is_location_sensitive`` is the species' current flag (endemic,
    protected or threatened): locations of such species are always
    generalized or withheld, which clients explain with it.
    """

    id: uuid.UUID
    scientific_name: str
    common_name_tr: str | None
    common_name_en: str | None
    category_code: str
    is_endemic: bool
    is_protected: bool
    is_location_sensitive: bool


class ObservationMediaOut(PublicSchema):
    """EXIF-free derivatives of the photo; ``null`` until the photo is processed.

    URLs of private derivatives are short-lived presigned links.
    """

    thumb_url: str | None
    display_url: str | None


class H3CellOut(PublicSchema):
    """An H3 cell as the standard lowercase hex string."""

    h3: str
    resolution: int


class ObservationLocationOut(PublicSchema):
    """The public representation of the location.

    ``hidden``: no coordinates and no cell. ``generalized``: the centre of the
    H3 cell and the cell. ``exact``: the point, the public altitude and the
    cell.
    """

    visibility: LocationVisibility
    latitude: float | None
    longitude: float | None
    public_altitude_m: float | None
    cell: H3CellOut | None


class ObservationOut(PublicSchema):
    """An observation as the API shows it.

    ``requested_location_visibility`` (the visibility the observer asked for)
    is only filled for the observer and ``null`` for everyone else.
    """

    id: uuid.UUID
    user: ObservationUserOut | None
    status: ObservationStatus
    category_code: str | None
    species: ObservationSpeciesOut | None
    suggested_species: ObservationSpeciesOut | None
    confidence_score: float | None
    rejection_reason: RejectionReason | None
    verification_method: VerificationMethod | None
    verified_at: AwareDatetime | None
    observed_at: AwareDatetime
    created_at: AwareDatetime
    visibility: ContentVisibility
    note: str | None
    media: ObservationMediaOut
    location: ObservationLocationOut
    requested_location_visibility: LocationVisibility | None


class ObservationCardOut(PublicSchema):
    """A verified observation in the list of a species (``GET /species/{id}/observations``).

    ``observer`` is ``null`` unless the observer is active and the caller may
    view their profile. ``location`` is the public representation of
    ``GET /observations/{id}``, but always ``null`` for a location-sensitive
    species (the heatmap is the only location view of such species) and for a
    hidden location.
    """

    id: uuid.UUID
    species: ObservationSpeciesOut
    observed_at: AwareDatetime
    verified_at: AwareDatetime | None
    media: ObservationMediaOut
    observer: PublicUserOut | None
    location: ObservationLocationOut | None
