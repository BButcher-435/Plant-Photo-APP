"""Pure helpers of the map service: contribution cells, lock keys, slippy tiles, windows, keys."""

from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta, timezone

import h3
import pytest
from pydantic import SecretStr

from app.core.config import SecuritySettings
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.geo import BBox, PublicPoint
from app.core.public_read import parse_bbox
from app.modules.map import service
from app.modules.observations.enums import ObservationStatus, VerificationMethod
from app.modules.observations.geo import latlng_to_cell
from app.modules.observations.service import (
    MapPointRow,
    ObservationCard,
    ProjectionFacts,
    PublicLocation,
)

SPIL = (38.6101, 27.4512)


def _facts(**overrides: object) -> ProjectionFacts:
    cell = latlng_to_cell(*SPIL, 7)
    values: dict[str, object] = {
        "observation_id": uuid.uuid4(),
        "user_id": uuid.uuid4(),
        "status": ObservationStatus.VERIFIED,
        "is_deleted": False,
        "visibility": ContentVisibility.PUBLIC,
        "location_visibility": LocationVisibility.GENERALIZED,
        "species_id": uuid.uuid4(),
        "category_code": "flower",
        "is_location_sensitive": False,
        "observed_at": datetime(2026, 4, 12, 9, 30, tzinfo=UTC),
        "verified_at": datetime(2026, 4, 12, 10, 0, tzinfo=UTC),
        "verification_method": VerificationMethod.AUTOMATIC,
        "confidence_score": 0.91,
        "media_id": uuid.uuid4(),
        "public_point": PublicPoint(*h3.cell_to_latlng(h3.int_to_str(cell))),
        "cell": cell,
        "cell_resolution": 7,
    }
    values.update(overrides)
    return ProjectionFacts(**values)


# --- Contributions ----------------------------------------------------------------------------


def test_contribution_cells_are_the_ancestors_of_the_stored_cell() -> None:
    cell = latlng_to_cell(*SPIL, 7)

    cells = service.contribution_cells(cell)

    for resolution in (4, 5, 6):
        expected = h3.cell_to_parent(h3.int_to_str(cell), resolution)
        assert cells[resolution] == h3.str_to_int(expected)


def test_a_coarse_stored_cell_leaves_the_finer_resolutions_empty() -> None:
    cells = service.contribution_cells(latlng_to_cell(*SPIL, 5))

    assert cells[4] is not None and cells[5] is not None
    assert cells[6] is None
    assert service.contribution_cells(latlng_to_cell(*SPIL, 3)) == {4: None, 5: None, 6: None}


def test_a_verified_public_observation_contributes() -> None:
    facts = _facts(is_location_sensitive=True)

    contribution = service.contribution_for(facts)

    assert contribution is not None
    assert contribution.observation_id == facts.observation_id
    assert contribution.species_id == facts.species_id
    assert contribution.category_code == "flower"
    assert contribution.month == 4
    assert contribution.is_sensitive is True
    assert contribution.observed_at == facts.observed_at
    assert contribution.group == service.ContributionGroup(
        contribution.species_id, 4, contribution.cell_r4
    )
    assert contribution.cell_r6 is not None


def test_the_month_is_the_utc_month() -> None:
    # 00:30 on 1 May in Istanbul is still 30 April in UTC.
    istanbul = timezone(timedelta(hours=3))
    facts = _facts(observed_at=datetime(2026, 5, 1, 0, 30, tzinfo=istanbul))

    contribution = service.contribution_for(facts)

    assert contribution is not None
    assert contribution.month == 4
    assert service.utc_month(datetime(2026, 12, 31, 23, 0, tzinfo=UTC)) == 12


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": ObservationStatus.PENDING},
        {"status": ObservationStatus.EXPERT_REVIEW},
        {"status": ObservationStatus.REJECTED},
        {"is_deleted": True},
        {"visibility": ContentVisibility.FOLLOWERS},
        {"visibility": ContentVisibility.PRIVATE},
        {
            "location_visibility": LocationVisibility.HIDDEN,
            "public_point": None,
            "cell": None,
            "cell_resolution": None,
        },
        {"cell": None, "cell_resolution": None},
        {"species_id": None, "category_code": None},
        {"category_code": None},
    ],
    ids=[
        "pending",
        "expert_review",
        "rejected",
        "deleted",
        "followers",
        "private",
        "hidden",
        "no_cell",
        "no_species",
        "no_category",
    ],
)
def test_observations_that_must_not_feed_the_heatmap(overrides: dict[str, object]) -> None:
    assert service.contribution_for(_facts(**overrides)) is None


def test_a_cell_coarser_than_resolution_4_does_not_contribute() -> None:
    coarse = latlng_to_cell(*SPIL, 3)

    assert service.contribution_for(_facts(cell=coarse, cell_resolution=3)) is None


def test_group_lock_keys_are_stable_signed_64_bit_values() -> None:
    species_id = uuid.UUID("01890000-0000-7000-8000-000000000001")
    group = service.ContributionGroup(species_id, 4, latlng_to_cell(*SPIL, 4))

    key = service.group_lock_key(group)

    assert key == service.group_lock_key(dataclasses.replace(group))
    assert -(2**63) <= key < 2**63
    assert key != service.group_lock_key(dataclasses.replace(group, month=5))
    assert key != service.group_lock_key(dataclasses.replace(group, species_id=uuid.uuid4()))


@pytest.mark.parametrize("resolution", [4, 5, 6, 7, 9])
def test_parent_r4_matches_h3(resolution: int) -> None:
    for latitude, longitude in (SPIL, (41.0151, 28.9796), (-33.86, 151.21), (0.0, 0.0)):
        cell = latlng_to_cell(latitude, longitude, resolution)
        assert service.parent_r4(cell) == h3.str_to_int(h3.cell_to_parent(h3.int_to_str(cell), 4))


def test_group_cells_are_the_descendants_of_the_res4_cell() -> None:
    root = latlng_to_cell(*SPIL, 4)
    group = service.ContributionGroup(uuid.uuid4(), 4, root)

    assert service.group_cells(group, 4) == [root]
    assert len(service.group_cells(group, 5)) == 7
    children = service.group_cells(group, 6)
    assert len(children) == 49
    assert all(service.parent_r4(cell) == root for cell in children)


# --- Slippy tiles -----------------------------------------------------------------------------


def test_tile_bounds_follow_web_mercator() -> None:
    world = service.SlippyTile(0, 0, 0).bbox()
    assert world.min_lon == -180.0 and world.max_lon == 180.0
    assert world.max_lat == pytest.approx(85.0511287798)
    assert world.min_lat == pytest.approx(-85.0511287798)

    north_east = service.SlippyTile(1, 1, 0).bbox()
    assert (north_east.min_lon, north_east.max_lon) == (0.0, 180.0)
    assert north_east.min_lat == pytest.approx(0.0, abs=1e-9)


def test_tiles_cover_the_viewport() -> None:
    viewport = parse_bbox("27.40,38.58,27.50,38.64")

    tiles = service.tiles_for_bbox(viewport, 12)

    assert {tile.zoom for tile in tiles} == {12}
    assert min(tile.bbox().min_lon for tile in tiles) <= viewport.min_lon
    assert max(tile.bbox().max_lon for tile in tiles) >= viewport.max_lon
    assert min(tile.bbox().min_lat for tile in tiles) <= viewport.min_lat
    assert max(tile.bbox().max_lat for tile in tiles) >= viewport.max_lat


def test_too_many_tiles_fall_back_to_a_coarser_zoom() -> None:
    viewport = parse_bbox("20,30,40,45")

    tiles = service.tiles_for_bbox(viewport, 18, max_tiles=16)

    assert 0 < len(tiles) <= 16
    zoom = tiles[0].zoom
    assert zoom < 18
    finer = service.tiles_for_bbox(viewport, zoom + 1, max_tiles=10_000)
    assert len(finer) > 16


def test_a_huge_viewport_ends_at_zoom_zero() -> None:
    tiles = service.tiles_for_bbox(parse_bbox("-179,-85,0,85"), 22, max_tiles=1)

    assert tiles == [service.SlippyTile(0, 0, 0)]


def test_point_rows_survive_the_cache_encoding() -> None:
    row = MapPointRow(
        observation_id=uuid.uuid4(),
        species_id=uuid.uuid4(),
        category_code="tree",
        latitude=38.123456789,
        longitude=27.987654321,
        observed_at=datetime(2026, 4, 12, 9, 30, tzinfo=UTC),
        media_id=uuid.uuid4(),
    )

    assert service.decode_point(service.encode_point(row)) == row


# --- Windows, ancestors and keys ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("month", "width", "expected"),
    [
        (4, 1, [3, 4, 5]),
        (1, 1, [1, 2, 12]),
        (12, 1, [1, 11, 12]),
        (6, 0, [6]),
        (7, 6, list(range(1, 13))),
    ],
)
def test_month_windows_wrap_around_the_year(month: int, width: int, expected: list[int]) -> None:
    assert service.month_window(month, width) == expected


def test_month_window_rejects_invalid_months() -> None:
    with pytest.raises(ValueError, match="month"):
        service.month_window(13, 1)


@pytest.mark.parametrize("resolution", [5, 6, 7])
def test_near_ancestor_is_the_res5_parent(resolution: int) -> None:
    near = h3.latlng_to_cell(*SPIL, resolution)

    assert service.near_ancestor(near) == h3.cell_to_parent(near, 5)


def test_current_month_is_istanbul_time() -> None:
    # 22:30 UTC on 31 January is already February in Istanbul (UTC+3).
    assert service.current_month(datetime(2026, 1, 31, 22, 30, tzinfo=UTC)) == 2
    assert service.current_month(datetime(2026, 1, 31, 20, 0, tzinfo=UTC)) == 1


def test_recent_cache_keys_never_contain_the_near_cell() -> None:
    security = SecuritySettings()
    near = h3.latlng_to_cell(*SPIL, 7)

    key = service.recent_cache_key(security, near, 20)

    assert near not in key
    assert key == service.recent_cache_key(security, near, 20)
    assert key != service.recent_cache_key(security, near, 21)
    assert key != service.recent_cache_key(security, h3.latlng_to_cell(41.0, 29.0, 7), 20)
    other_secret = SecuritySettings(
        jwt_secret=SecretStr("another-secret-of-sufficient-length-0123")
    )
    assert key != service.recent_cache_key(other_secret, near, 20)


def test_inside_is_inclusive() -> None:
    box = BBox(27.0, 38.0, 28.0, 39.0)

    assert service._inside(box, 38.0, 27.0)
    assert service._inside(box, 39.0, 28.0)
    assert not service._inside(box, 39.0001, 27.5)


def test_recent_cards_survive_the_cache_encoding() -> None:
    card = ObservationCard(
        observation_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        species_id=uuid.uuid4(),
        category_code="tree",
        observed_at=datetime(2026, 4, 12, 9, 30, tzinfo=UTC),
        verified_at=datetime(2026, 4, 12, 10, 0, tzinfo=UTC),
        visibility=ContentVisibility.PUBLIC,
        location=PublicLocation(
            visibility=LocationVisibility.EXACT,
            latitude=38.1,
            longitude=27.2,
            public_altitude_m=512.5,
            cell=h3.latlng_to_cell(38.1, 27.2, 7),
            cell_resolution=7,
        ),
        media_id=uuid.uuid4(),
        is_deleted=False,
        status=ObservationStatus.VERIFIED,
    )

    encoded = service._encode_card(card)

    assert service._decode_card(encoded) == card
    assert "altitude_m" not in str(encoded)
