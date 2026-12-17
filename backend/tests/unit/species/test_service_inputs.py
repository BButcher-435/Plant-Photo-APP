"""Service input checks that run before any database access, and cover selection."""

from __future__ import annotations

import math
import uuid
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.species import service


class _UnusedSession:
    """A session stand-in that fails the test if any database call is made."""

    def __getattr__(self, name: str) -> Any:
        pytest.fail(f"the database was used ({name}) before the input was validated")


def _session() -> AsyncSession:
    return cast(AsyncSession, _UnusedSession())


# --- habitat_relation -----------------------------------------------------------------------

RAW_LATITUDE = 38.6123457
RAW_LONGITUDE = 27.4312345


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [
        (math.nan, RAW_LONGITUDE),
        (RAW_LATITUDE, math.inf),
        (90.5, RAW_LONGITUDE),
        (-90.5, RAW_LONGITUDE),
        (RAW_LATITUDE, 180.5),
        (RAW_LATITUDE, -180.5),
        (True, RAW_LONGITUDE),
        ("38.6", RAW_LONGITUDE),
    ],
)
async def test_habitat_relation_rejects_invalid_points_without_quoting_them(
    latitude: Any, longitude: Any
) -> None:
    with pytest.raises(ValueError, match="finite WGS84 degrees") as caught:
        await service.habitat_relation(
            _session(), uuid.uuid4(), latitude=latitude, longitude=longitude
        )

    message = str(caught.value)
    assert "38.6" not in message
    assert "27.43" not in message


# --- add_reference_media ------------------------------------------------------------------------


async def _add(**overrides: Any) -> service.ReferenceImage:
    values: dict[str, Any] = {
        "media_id": None,
        "object_key": "species/anemone/cover.webp",
        "license": "CC BY 4.0",
        "attribution": "A. Botanist",
        "source_url": "https://example.org/anemone",
        "is_primary": False,
    }
    values.update(overrides)
    return await service.add_reference_media(_session(), uuid.uuid4(), **values)


@pytest.mark.parametrize(
    "object_key",
    [
        "",
        " species/a.webp",
        "/species/a.webp",
        "uploads/species_reference/2026/12/system/a.webp",
        "ingested/species_reference/2026/12/system/a.webp",
        "k" * 513,
    ],
)
async def test_reference_images_must_be_public_objects(object_key: str) -> None:
    with pytest.raises(service.InvalidReferenceImageError) as caught:
        await _add(object_key=object_key)

    assert caught.value.code == "invalid_reference_image"
    assert caught.value.status_code == 422


@pytest.mark.parametrize(
    "overrides",
    [
        {"source_url": "ftp://example.org/a.webp"},
        {"source_url": "javascript:alert(1)"},
        {"source_url": "https://example.org/" + "a" * 1024},
        {"license": "L" * 65},
        {"attribution": "A" * 256},
    ],
)
async def test_reference_image_texts_are_checked(overrides: dict[str, Any]) -> None:
    with pytest.raises(service.InvalidReferenceImageError):
        await _add(**overrides)


# --- Covers -------------------------------------------------------------------------------------


def _image(*, is_primary: bool, sort_order: int) -> service.ReferenceImage:
    return service.ReferenceImage(
        id=uuid.uuid4(),
        species_id=uuid.uuid4(),
        media_id=None,
        object_key=f"species/{sort_order}.webp",
        license=None,
        attribution=None,
        source_url=None,
        is_primary=is_primary,
        sort_order=sort_order,
    )


def test_the_cover_is_the_primary_image_else_the_first() -> None:
    first = _image(is_primary=False, sort_order=0)
    second = _image(is_primary=False, sort_order=1)
    primary = _image(is_primary=True, sort_order=2)

    assert service.choose_cover([second, primary, first]) is primary
    assert service.choose_cover([second, first]) is first
    assert service.choose_cover([]) is None


def test_briefs_are_immutable_values() -> None:
    brief = service.SpeciesBrief(
        id=uuid.uuid4(),
        scientific_name="Anemone coronaria",
        common_name_tr="Anemon lalesi",
        common_name_en=None,
        category_code="flower",
        is_endemic=True,
        is_protected=False,
        iucn_status=None,
        is_location_sensitive=True,
        rarity_score=0.8,
        active_months=(2, 3, 4, 5),
        external_refs={"gbif_key": 3033830},
        has_habitat_range=True,
        is_active=True,
    )

    with pytest.raises(AttributeError):
        brief.is_location_sensitive = False  # type: ignore[misc]
