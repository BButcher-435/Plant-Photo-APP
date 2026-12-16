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

import unicodedata
import uuid
from typing import Final

from pydantic import AwareDatetime, Field, field_validator

from app.core.enums import ContentVisibility, LocationVisibility
from app.core.schemas import PublicSchema, RequestSchema
from app.modules.observations.enums import (
    LocationSource,
    ObservationStatus,
    RejectionReason,
    VerificationMethod,
)

NOTE_MAX_LENGTH: Final = 2000
# Raw input bound, so an oversized note costs no normalisation work.
NOTE_INPUT_MAX_LENGTH: Final = 4 * NOTE_MAX_LENGTH
CATEGORY_CODE_MAX_LENGTH: Final = 32
# Physical bounds of a GPS altitude on Earth (Challenger Deep to above Everest).
MIN_ALTITUDE_M: Final = -11_000.0
MAX_ALTITUDE_M: Final = 9_000.0
MAX_COORDINATE_UNCERTAINTY_M: Final = 100_000.0
# Line breaks and tabs are text; every other control character is rejected.
_ALLOWED_CONTROLS: Final = frozenset("\n\t")
# Bidirectional embedding/override/isolate controls: they let a text render
# as a different one (spoofing) in other users' clients.
_BIDI_CONTROLS: Final = frozenset(
    chr(code) for code in (0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A))
)


def normalize_note(value: str | None) -> str | None:
    """NFC normalised, line endings unified to ``\\n`` and stripped; blank becomes ``None``.

    At most :data:`NOTE_MAX_LENGTH` characters. Control characters other than
    line breaks and tabs (NUL included, which PostgreSQL cannot store) and
    bidirectional controls are rejected: notes are shown to other users.
    """
    if value is None:
        return None
    candidate = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    candidate = candidate.strip()
    if not candidate:
        return None
    if len(candidate) > NOTE_MAX_LENGTH:
        msg = f"note must be at most {NOTE_MAX_LENGTH} characters"
        raise ValueError(msg)
    if any(
        char in _BIDI_CONTROLS
        or (unicodedata.category(char) == "Cc" and char not in _ALLOWED_CONTROLS)
        for char in candidate
    ):
        msg = "note must not contain control characters"
        raise ValueError(msg)
    return candidate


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
        max_length=NOTE_INPUT_MAX_LENGTH,
        description=f"Free text, at most {NOTE_MAX_LENGTH} characters after normalisation",
    )
    visibility: ContentVisibility = ContentVisibility.PUBLIC
    location_visibility: LocationVisibility | None = None

    @field_validator("note")
    @classmethod
    def _note(cls, value: str | None) -> str | None:
        return normalize_note(value)


class ObservationUserOut(PublicSchema):
    """The observer's public profile (``null`` for an anonymised account)."""

    id: uuid.UUID
    username: str
    display_name: str | None


class ObservationSpeciesOut(PublicSchema):
    """An encyclopedia entry referenced by an observation."""

    id: uuid.UUID
    scientific_name: str
    common_name_tr: str | None
    common_name_en: str | None
    category_code: str
    is_endemic: bool
    is_protected: bool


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
