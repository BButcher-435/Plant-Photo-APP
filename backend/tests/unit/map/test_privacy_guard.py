"""SensitiveLocationGuard: every map privacy rule, one test each."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.core.config import GeoSettings
from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION
from app.modules.map.privacy import (
    MAX_CLUSTER_RESOLUTION,
    MIN_CLUSTER_RESOLUTION,
    InvalidResolutionError,
    SensitiveLocationGuard,
)


@dataclass(frozen=True)
class _Species:
    is_location_sensitive: bool


def _guard(**geo: object) -> SensitiveLocationGuard:
    return SensitiveLocationGuard(GeoSettings.model_validate(geo))


def test_default_configuration_serves_resolutions_4_to_6() -> None:
    assert _guard().heatmap_resolutions == (4, 5, 6)


def test_resolutions_finer_than_the_sensitive_resolution_are_never_served() -> None:
    # A configuration that bypasses validation must not open a finer layer.
    geo = GeoSettings.model_construct(
        srid=4326,
        sensitive_h3_resolution=5,
        generalized_h3_resolution=7,
        heatmap_h3_resolutions=(4, 5, 6, 7),
    )
    guard = SensitiveLocationGuard(geo)

    assert guard.heatmap_resolutions == (4, 5)
    for refused in (6, 7):
        with pytest.raises(InvalidResolutionError) as error:
            guard.check_heatmap_resolution(refused)
        assert error.value.code == "invalid_resolution"
        assert error.value.status_code == 422


def test_resolutions_above_the_absolute_bound_are_refused_whatever_the_settings_say() -> None:
    geo = GeoSettings.model_construct(
        srid=4326,
        sensitive_h3_resolution=9,
        generalized_h3_resolution=9,
        heatmap_h3_resolutions=(5, 8, 9),
    )
    guard = SensitiveLocationGuard(geo)

    assert guard.heatmap_resolutions == (5,)
    assert max(guard.heatmap_resolutions) <= MAX_SENSITIVE_H3_RESOLUTION
    with pytest.raises(InvalidResolutionError):
        guard.check_heatmap_resolution(8)


def test_a_configuration_without_a_safe_resolution_is_rejected() -> None:
    geo = GeoSettings.model_construct(
        srid=4326,
        sensitive_h3_resolution=3,
        generalized_h3_resolution=7,
        heatmap_h3_resolutions=(5,),
    )

    with pytest.raises(ValueError, match="coarse enough"):
        SensitiveLocationGuard(geo)


def test_only_configured_resolutions_are_accepted() -> None:
    guard = _guard(heatmap_h3_resolutions=(5, 6))

    assert guard.check_heatmap_resolution(5) == 5
    assert guard.check_heatmap_resolution(6) == 6
    for refused in (0, 3, 4, 7, 15):
        with pytest.raises(InvalidResolutionError):
            guard.check_heatmap_resolution(refused)


@pytest.mark.parametrize(
    ("zoom", "resolution"),
    [(0, 4), (3, 4), (6, 4), (7, 5), (8, 5), (9, 6), (12, 6), (20, 6), (22, 6)],
)
def test_zoom_maps_to_a_heatmap_resolution(zoom: int, resolution: int) -> None:
    assert _guard().heatmap_resolution_for_zoom(zoom) == resolution


@pytest.mark.parametrize(
    ("configured", "zoom", "resolution"),
    [
        ((5, 6), 3, 5),  # every served resolution is finer than wanted: the coarsest
        ((5, 6), 8, 5),
        ((4, 5), 12, 5),  # clamped down to the finest served one
        ((5,), 0, 5),
        ((5,), 20, 5),
        ((4, 5, 6), 7, 5),
    ],
)
def test_zoom_resolution_is_clamped_into_the_served_set(
    configured: tuple[int, ...], zoom: int, resolution: int
) -> None:
    guard = _guard(heatmap_h3_resolutions=configured)

    assert guard.heatmap_resolution_for_zoom(zoom) == resolution


def test_coarser_resolutions_are_listed_finest_first() -> None:
    guard = _guard()

    assert guard.coarser_or_equal(6) == (6, 5, 4)
    assert guard.coarser_or_equal(5) == (5, 4)
    assert guard.coarser_or_equal(4) == (4,)


@pytest.mark.parametrize(
    ("zoom", "resolution"),
    [(0, 2), (4, 2), (5, 2), (6, 3), (9, 6), (12, 9), (13, 9), (22, 9)],
)
def test_cluster_resolution_is_zoom_minus_3_clamped(zoom: int, resolution: int) -> None:
    assert SensitiveLocationGuard.cluster_resolution(zoom) == resolution
    assert MIN_CLUSTER_RESOLUTION <= resolution <= MAX_CLUSTER_RESOLUTION


def test_sensitive_and_unknown_species_are_never_points() -> None:
    assert SensitiveLocationGuard.may_show_point(_Species(is_location_sensitive=False)) is True
    assert SensitiveLocationGuard.may_show_point(_Species(is_location_sensitive=True)) is False
    assert SensitiveLocationGuard.may_show_point(None) is False


def test_the_habitat_of_a_sensitive_species_is_never_revealed() -> None:
    sensitive = _Species(is_location_sensitive=True)
    common = _Species(is_location_sensitive=False)

    assert SensitiveLocationGuard.habitat_flag(sensitive, in_habitat=True) is None
    assert SensitiveLocationGuard.habitat_flag(sensitive, in_habitat=False) is None
    assert SensitiveLocationGuard.habitat_flag(common, in_habitat=True) is True
    assert SensitiveLocationGuard.habitat_flag(common, in_habitat=False) is False
