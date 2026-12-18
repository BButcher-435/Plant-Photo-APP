"""Tile caching, points versus clusters and heatmap tiles, with the data access faked."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import h3
import pytest

from app.core import jsoncodec
from app.core.config import GeoSettings, MapSettings
from app.core.geo import BBox
from app.core.public_read import parse_bbox
from app.modules.map import service
from app.modules.map.privacy import SensitiveLocationGuard
from app.modules.media import service as media_service
from app.modules.observations import service as observations_service
from app.modules.observations.service import MapPointRow
from app.modules.species import service as species_service

GUARD = SensitiveLocationGuard(GeoSettings())
VIEWPORT = parse_bbox("27.30,38.50,27.60,38.70")
NOW = datetime(2026, 4, 12, 12, 0, tzinfo=UTC)


class FakeTileCache:
    """In-memory stand-in for :class:`app.modules.map.service.TileCache`."""

    def __init__(self) -> None:
        self.values: dict[str, Any] = {}
        self.reads: list[list[str]] = []
        self.writes: list[dict[str, Any]] = []

    async def get_many(self, keys: Sequence[str]) -> dict[str, Any]:
        self.reads.append(list(keys))
        return {key: self.values[key] for key in keys if key in self.values}

    async def get_raw_many(self, keys: Sequence[str]) -> dict[str, bytes]:
        """The cached values as the JSON documents Redis would return."""
        self.reads.append(list(keys))
        return {key: jsoncodec.dumps(self.values[key]) for key in keys if key in self.values}

    async def set_many(self, values: Mapping[str, Any], *, ttl_seconds: float) -> None:
        assert ttl_seconds > 0
        self.writes.append(dict(values))
        self.values.update(values)


def _brief(species_id: uuid.UUID, *, sensitive: bool = False) -> species_service.SpeciesBrief:
    return species_service.SpeciesBrief(
        id=species_id,
        scientific_name=f"Testia {species_id.hex[:6]}",
        common_name_tr=None,
        common_name_en=None,
        category_code="flower",
        is_endemic=sensitive,
        is_protected=False,
        iucn_status=None,
        is_location_sensitive=sensitive,
        rarity_score=0.0,
        active_months=None,
        external_refs={},
        has_habitat_range=False,
        is_active=True,
    )


def _row(latitude: float, longitude: float, species_id: uuid.UUID, age_minutes: int) -> MapPointRow:
    return MapPointRow(
        observation_id=uuid.uuid4(),
        species_id=species_id,
        category_code="flower",
        latitude=latitude,
        longitude=longitude,
        observed_at=NOW - timedelta(minutes=age_minutes),
        media_id=uuid.uuid4(),
    )


class FakeData:
    """Public points of a fake observations service and species briefs."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.rows: list[MapPointRow] = []
        self.briefs: dict[uuid.UUID, species_service.SpeciesBrief] = {}
        self.point_queries: list[tuple[BBox, int]] = []
        # Observations deleted, revoked or no longer public since they were cached.
        self.withdrawn: set[uuid.UUID] = set()
        self.recheck_queries: list[list[uuid.UUID]] = []
        monkeypatch.setattr(observations_service, "public_points_in_bbox", self._points)
        monkeypatch.setattr(observations_service, "public_observation_ids", self._public_ids)
        monkeypatch.setattr(species_service, "get_species_briefs", self._species)
        monkeypatch.setattr(media_service, "get_media_briefs", self._media)
        monkeypatch.setattr(media_service, "get_media_variants", self._media)

    async def _points(
        self,
        session: object,
        *,
        bbox: BBox,
        category_code: str | None,
        species_id: uuid.UUID | None,
        limit: int,
    ) -> list[MapPointRow]:
        self.point_queries.append((bbox, limit))
        inside = [row for row in self.rows if service._inside(bbox, row.latitude, row.longitude)]
        inside.sort(key=lambda row: row.observed_at, reverse=True)
        return inside[:limit]

    async def _public_ids(self, session: object, ids: object) -> set[uuid.UUID]:
        wanted = list(ids)  # type: ignore[call-overload]
        self.recheck_queries.append(wanted)
        return {observation_id for observation_id in wanted if observation_id not in self.withdrawn}

    async def _species(
        self, session: object, ids: object
    ) -> dict[uuid.UUID, species_service.SpeciesBrief]:
        wanted = set(ids)  # type: ignore[call-overload]
        return {key: value for key, value in self.briefs.items() if key in wanted}

    async def _media(self, session: object, ids: object) -> dict[uuid.UUID, object]:
        return {}

    def species(self, *, sensitive: bool = False) -> uuid.UUID:
        species_id = uuid.uuid4()
        self.briefs[species_id] = _brief(species_id, sensitive=sensitive)
        return species_id


@pytest.fixture
def data(monkeypatch: pytest.MonkeyPatch) -> FakeData:
    return FakeData(monkeypatch)


def _settings(**overrides: Any) -> MapSettings:
    values: dict[str, Any] = {"points_max": 3, "points_scan_max": 10, "cluster_max_zoom": 13}
    values.update(overrides)
    return MapSettings(**values)


async def _observations(
    data: FakeData, cache: FakeTileCache, zoom: int, settings: MapSettings, bbox: BBox = VIEWPORT
) -> service.MapObservationsResult:
    return await service.map_observations(
        None,  # type: ignore[arg-type]
        cache,  # type: ignore[arg-type]
        service.PointsQuery(bbox=bbox, zoom=zoom),
        guard=GUARD,
        settings=settings,
    )


async def test_few_points_are_returned_newest_first_without_sensitive_species(
    data: FakeData,
) -> None:
    common = data.species()
    endemic = data.species(sensitive=True)
    older = _row(38.60, 27.45, common, age_minutes=30)
    newer = _row(38.61, 27.46, common, age_minutes=5)
    data.rows = [older, newer, _row(38.62, 27.47, endemic, age_minutes=1)]

    result = await _observations(data, FakeTileCache(), 10, _settings())

    assert result.mode == "points"
    assert [point.row.observation_id for point in result.points] == [
        newer.observation_id,
        older.observation_id,
    ]
    assert all(not point.species.is_location_sensitive for point in result.points)


async def test_many_points_become_clusters_at_zoom_minus_3(data: FakeData) -> None:
    common = data.species()
    data.rows = [_row(38.55 + 0.01 * i, 27.35 + 0.02 * i, common, i) for i in range(6)]

    result = await _observations(data, FakeTileCache(), 9, _settings())

    assert result.mode == "clusters"
    assert result.points == []
    assert sum(cluster.count for cluster in result.clusters) == 6
    for cluster in result.clusters:
        assert h3.get_resolution(cluster.cell) == 6
        assert (cluster.latitude, cluster.longitude) == pytest.approx(
            h3.cell_to_latlng(cluster.cell)
        )


async def test_sensitive_species_are_not_clustered_either(data: FakeData) -> None:
    common = data.species()
    endemic = data.species(sensitive=True)
    data.rows = [_row(38.55 + 0.01 * i, 27.35 + 0.02 * i, common, i) for i in range(4)]
    data.rows += [_row(38.56 + 0.01 * i, 27.36 + 0.02 * i, endemic, i) for i in range(5)]

    result = await _observations(data, FakeTileCache(), 9, _settings())

    assert result.mode == "clusters"
    assert sum(cluster.count for cluster in result.clusters) == 4


async def test_high_zoom_always_returns_points_capped_at_points_max(data: FakeData) -> None:
    common = data.species()
    data.rows = [_row(38.60 + 0.001 * i, 27.45, common, age_minutes=i) for i in range(6)]

    result = await _observations(
        data, FakeTileCache(), 13, _settings(), bbox=parse_bbox("27.44,38.59,27.46,38.62")
    )

    assert result.mode == "points"
    assert len(result.points) == 3
    assert [point.row.observed_at for point in result.points] == sorted(
        (point.row.observed_at for point in result.points), reverse=True
    )


async def test_a_tile_at_its_scan_limit_forces_clusters(data: FakeData) -> None:
    common = data.species()
    # 10 points in the tile but outside the viewport, 2 inside: the tile is truncated.
    data.rows = [_row(38.75 + 0.001 * i, 27.65, common, age_minutes=i) for i in range(10)]
    data.rows += [_row(38.60, 27.45, common, age_minutes=100 + i) for i in range(2)]
    bbox = parse_bbox("27.40,38.55,27.50,38.65")

    result = await _observations(data, FakeTileCache(), 3, _settings(), bbox=bbox)

    assert result.mode == "clusters"


async def test_tiles_are_cached_and_points_outside_the_viewport_dropped(data: FakeData) -> None:
    common = data.species()
    inside = _row(38.60, 27.45, common, age_minutes=1)
    outside = _row(38.80, 27.70, common, age_minutes=2)
    data.rows = [inside, outside]
    cache = FakeTileCache()

    first = await _observations(data, cache, 10, _settings())
    queries = len(data.point_queries)
    data.rows.append(_row(38.61, 27.46, common, age_minutes=0))
    second = await _observations(data, cache, 10, _settings())

    assert queries >= 1
    assert len(data.point_queries) == queries  # every tile came from the cache
    assert [point.row.observation_id for point in first.points] == [inside.observation_id]
    assert [point.row for point in second.points] == [point.row for point in first.points]
    assert all(key.startswith("z10:") for key in cache.values)
    assert all(limit == 10 for _, limit in data.point_queries)


async def test_points_on_tile_borders_are_counted_once(data: FakeData) -> None:
    common = data.species()
    tile = service.SlippyTile(10, 590, 400).bbox()
    border = _row((tile.min_lat + tile.max_lat) / 2, tile.max_lon, common, age_minutes=1)
    data.rows = [border]
    bbox = BBox(tile.min_lon, tile.min_lat, tile.max_lon + 0.2, tile.max_lat)

    result = await _observations(data, FakeTileCache(), 10, _settings(), bbox=bbox)

    assert [point.row.observation_id for point in result.points] == [border.observation_id]


async def test_cached_points_are_checked_again_and_replaced_from_the_next_rows(
    data: FakeData,
) -> None:
    common = data.species()
    rows = [_row(38.60 + 0.001 * i, 27.45, common, age_minutes=i) for i in range(6)]
    data.rows = list(rows)
    cache = FakeTileCache()
    bbox = parse_bbox("27.44,38.59,27.46,38.62")
    first = await _observations(data, cache, 13, _settings(), bbox=bbox)
    assert [point.row for point in first.points] == rows[:3]

    # The two newest were deleted (or revoked) after their tile was cached.
    data.withdrawn = {rows[0].observation_id, rows[1].observation_id}
    queries = len(data.point_queries)
    second = await _observations(data, cache, 13, _settings(), bbox=bbox)

    assert len(data.point_queries) == queries  # served from the cache...
    assert [point.row for point in second.points] == rows[2:5]  # ...but checked again
    # One query per round: the page, then the replacements of the dropped rows.
    assert [len(ids) for ids in data.recheck_queries[-2:]] == [3, 2]


async def test_cached_clusters_count_only_rows_that_are_still_public(data: FakeData) -> None:
    common = data.species()
    data.rows = [_row(38.55 + 0.01 * i, 27.35 + 0.02 * i, common, i) for i in range(6)]
    cache = FakeTileCache()
    await _observations(data, cache, 9, _settings())
    data.withdrawn = {data.rows[0].observation_id}

    result = await _observations(data, cache, 9, _settings())

    assert result.mode == "clusters"
    assert sum(cluster.count for cluster in result.clusters) == 5


async def test_heatmap_tiles_are_loaded_in_one_query_then_served_from_the_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolution = 6
    _, cells = await service.select_heatmap_cells(VIEWPORT, resolution, guard=GUARD, max_cells=4000)
    counted = {int(h3.str_to_int(cells[0])): 3, int(h3.str_to_int(cells[-1])): 7}
    calls: list[list[int]] = []

    async def counts(
        session: object, *, resolution: int, cells: Sequence[int], query: object
    ) -> dict[int, int]:
        calls.append(list(cells))
        return {cell: total for cell, total in counted.items() if cell in set(cells)}

    monkeypatch.setattr(service, "_heatmap_counts", counts)
    cache = FakeTileCache()
    query = service.HeatmapQuery(bbox=VIEWPORT, resolution=resolution)

    first = await service.heatmap(
        None,  # type: ignore[arg-type]
        cache,  # type: ignore[arg-type]
        query,
        guard=GUARD,
        settings=MapSettings(),
    )
    second = await service.heatmap(
        None,  # type: ignore[arg-type]
        cache,  # type: ignore[arg-type]
        query,
        guard=GUARD,
        settings=MapSettings(),
    )

    assert len(calls) == 1
    tiles = {h3.cell_to_parent(cell, resolution - 2) for cell in cells}
    assert len(cache.values) == len(tiles)
    # The query asked for every child of the missing tiles, not only the viewport cells.
    assert len(calls[0]) == sum(len(h3.cell_to_children(tile, resolution)) for tile in tiles)
    assert first == second
    assert first.resolution == resolution
    assert {(cell.cell, cell.count) for cell in first.cells} == {
        (cells[0], 3),
        (cells[-1], 7),
    }
    assert first.max_count == 7
    for cell in first.cells:
        assert (cell.latitude, cell.longitude) == pytest.approx(h3.cell_to_latlng(cell.cell))


async def test_malformed_cached_tiles_are_reloaded(data: FakeData) -> None:
    common = data.species()
    row = _row(38.60, 27.45, common, age_minutes=1)
    data.rows = [row]
    cache = FakeTileCache()
    await _observations(data, cache, 10, _settings())
    for key in cache.values:
        cache.values[key] = [["not", "a", "row"]]

    result = await _observations(data, cache, 10, _settings())

    assert [point.row for point in result.points] == [row]
    assert all(
        isinstance(value[0][0], str) and len(value[0]) == len(service.encode_point(row))
        for value in cache.values.values()
        if value
    )
