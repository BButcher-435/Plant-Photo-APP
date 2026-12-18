"""Heatmap cell selection: the estimate before enumeration, coarser steps, the exact re-check."""

from __future__ import annotations

import math
import time

import h3
import pytest

from app.core.config import GeoSettings
from app.core.public_read import parse_bbox
from app.modules.map import service
from app.modules.map.privacy import InvalidResolutionError, SensitiveLocationGuard

GUARD = SensitiveLocationGuard(GeoSettings())
# Manisa and its surroundings (~0.6 x 0.4 degrees).
MANISA = parse_bbox("27.2,38.45,27.8,38.85")
# The largest viewport parse_bbox accepts: almost half the globe.
WORLD = parse_bbox("-179.99,-85,0,85")


def test_viewport_area_matches_the_sphere() -> None:
    # One degree by one degree at the equator: ~111.19 km by ~111.19 km.
    assert service.bbox_area_km2(parse_bbox("0,0,1,1")) == pytest.approx(12_364, rel=1e-3)
    # Half of the band between +-85 degrees: pi R^2 * 2 sin(85 deg).
    half_band = parse_bbox("-90,-85,89.99999,85")
    expected = math.pi * service.EARTH_RADIUS_KM**2 * 2 * math.sin(math.radians(85))
    assert service.bbox_area_km2(half_band) == pytest.approx(expected, rel=1e-4)


@pytest.mark.parametrize("resolution", [4, 5, 6])
def test_the_estimate_is_close_to_the_enumerated_count(resolution: int) -> None:
    aegean = parse_bbox("26,37,30,41")

    estimate = service.estimate_cell_count(aegean, resolution)
    exact = len(service.enumerate_cells(aegean, resolution))

    assert exact == pytest.approx(estimate, rel=0.2)


def test_enumeration_covers_a_viewport_smaller_than_a_cell() -> None:
    tiny = parse_bbox("27.4500,38.6100,27.4501,38.6101")

    cells = service.enumerate_cells(tiny, 4)

    assert h3.latlng_to_cell(38.61005, 27.45005, 4) in cells
    assert all(h3.get_resolution(cell) == 4 for cell in cells)


async def test_a_world_viewport_at_zoom_20_is_refused_in_under_50_ms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def never(*_: object) -> list[str]:
        raise AssertionError("cells must not be enumerated for a refused viewport")

    monkeypatch.setattr(service, "enumerate_cells", never)
    started = time.perf_counter()

    with pytest.raises(service.BBoxTooLargeError) as error:
        await service.select_heatmap_cells(
            WORLD, GUARD.heatmap_resolution_for_zoom(20), guard=GUARD, max_cells=4000
        )

    assert time.perf_counter() - started < 0.05
    assert error.value.code == "bbox_too_large"
    assert error.value.status_code == 422


async def test_the_requested_resolution_is_kept_when_the_viewport_is_small() -> None:
    resolution, cells = await service.select_heatmap_cells(MANISA, 6, guard=GUARD, max_cells=4000)

    assert resolution == 6
    assert cells == service.enumerate_cells(MANISA, 6)


async def test_large_viewports_step_to_a_coarser_resolution() -> None:
    # Western Turkey: ~3000 cells at res 5, ~21000 at res 6.
    west = parse_bbox("24,35,34,43")

    resolution, cells = await service.select_heatmap_cells(west, 6, guard=GUARD, max_cells=4000)

    assert resolution == 5
    assert 0 < len(cells) <= 4000
    assert all(h3.get_resolution(cell) == 5 for cell in cells)


async def test_the_exact_count_is_rechecked_after_the_estimate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []
    real = service.enumerate_cells

    def counting(bbox: object, resolution: int) -> list[str]:
        calls.append(resolution)
        return real(MANISA, resolution)

    monkeypatch.setattr(service, "enumerate_cells", counting)
    exact_r6 = len(real(MANISA, 6))
    exact_r5 = len(real(MANISA, 5))
    estimate_r6 = service.estimate_cell_count(MANISA, 6)
    # A limit the res-6 estimate passes (within the 1.2 slack) but its exact count does not.
    limit = exact_r6 - 1
    assert estimate_r6 <= service.ESTIMATE_SLACK * limit
    assert exact_r5 <= limit

    resolution, _ = await service.select_heatmap_cells(MANISA, 6, guard=GUARD, max_cells=limit)

    assert calls == [6, 5]
    assert resolution == 5


async def test_a_refused_resolution_is_never_enumerated(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*_: object) -> list[str]:
        raise AssertionError("cells must not be enumerated at a refused resolution")

    monkeypatch.setattr(service, "enumerate_cells", never)

    with pytest.raises(InvalidResolutionError):
        await service.select_heatmap_cells(MANISA, 7, guard=GUARD, max_cells=4000)
