"""The endemic privacy guard: the location rules every map endpoint applies (FOG-6).

:class:`SensitiveLocationGuard` centralises them, so no endpoint can apply
one rule and forget another:

* **Points**: a location-sensitive species (endemic, protected, threatened)
  never appears as a point, a point cluster or a "recent nearby" card. The
  observations service already excludes observations whose sensitivity
  snapshot is set; the guard additionally checks the species' CURRENT
  sensitivity (:meth:`may_show_point`), so a species that became sensitive
  after its observations were verified disappears from the point layers at
  once.
* **Heatmap**: it mixes sensitive and non-sensitive species, so no
  resolution finer than ``geo.sensitive_h3_resolution`` (and never finer
  than :data:`~app.core.geo.MAX_SENSITIVE_H3_RESOLUTION`) is ever served,
  whatever the configuration or the request says
  (:attr:`heatmap_resolutions`, :meth:`check_heatmap_resolution`). Heatmap
  outputs are cells, cell centres and counts only.
* **Discoverable here**: the habitat polygon of a sensitive species is
  never used (no ``in_habitat`` flag and no habitat bonus, see
  :meth:`habitat_flag`); such a species can only appear through its
  aggregated resolution-5 heatmap counts.

Zoom levels map to resolutions here too (:meth:`heatmap_resolution_for_zoom`,
:meth:`cluster_resolution`), so the bound is applied where the resolution is
chosen. Everything is pure (no I/O).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final, Protocol

from app.core.config import GeoSettings
from app.core.errors import ValidationError
from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION

# Web map zoom levels the endpoints accept.
MIN_ZOOM: Final = 0
MAX_ZOOM: Final = 22
# Heatmap: zoom <= 6 -> res 4, zoom 7..8 -> res 5, zoom >= 9 -> res 6 (before clamping).
_HEATMAP_ZOOM_STEPS: Final = ((6, 4), (8, 5))
_HEATMAP_FINEST_FOR_ZOOM: Final = 6
# Point clusters: clamp(zoom - 3, 2, 9).
CLUSTER_ZOOM_OFFSET: Final = 3
MIN_CLUSTER_RESOLUTION: Final = 2
MAX_CLUSTER_RESOLUTION: Final = 9


class SensitivityAware(Protocol):
    """Anything that knows whether its species is location-sensitive (a species brief)."""

    @property
    def is_location_sensitive(self) -> bool: ...


class InvalidResolutionError(ValidationError):
    default_code = "invalid_resolution"
    default_detail = "This heatmap resolution is not served."


class SensitiveLocationGuard:
    """The map privacy rules for one geo configuration (see the module docstring)."""

    def __init__(self, geo: GeoSettings) -> None:
        ceiling = min(geo.sensitive_h3_resolution, MAX_SENSITIVE_H3_RESOLUTION)
        allowed = tuple(
            sorted(
                {resolution for resolution in geo.heatmap_h3_resolutions if resolution <= ceiling}
            )
        )
        if not allowed:
            # GeoSettings validation makes this impossible; settings built
            # without validation must not open a finer layer instead.
            msg = "no heatmap resolution is coarse enough for sensitive locations"
            raise ValueError(msg)
        self._resolutions = allowed

    @property
    def heatmap_resolutions(self) -> tuple[int, ...]:
        """The resolutions the heatmap may be served at, ascending (coarse to fine)."""
        return self._resolutions

    def check_heatmap_resolution(self, resolution: int) -> int:
        """``resolution`` if it may be served, else :class:`InvalidResolutionError`."""
        if resolution not in self._resolutions:
            allowed = ", ".join(str(value) for value in self._resolutions)
            msg = f"resolution must be one of {allowed}"
            raise InvalidResolutionError(msg)
        return resolution

    def heatmap_resolution_for_zoom(self, zoom: int) -> int:
        """The heatmap resolution of a zoom level, clamped into the served ones.

        The zoom mapping gives the finest resolution wanted; the result is the
        finest served resolution not finer than it, or the coarsest served one
        when every served resolution is finer.
        """
        wanted = _HEATMAP_FINEST_FOR_ZOOM
        for max_zoom, resolution in _HEATMAP_ZOOM_STEPS:
            if zoom <= max_zoom:
                wanted = resolution
                break
        candidates = [resolution for resolution in self._resolutions if resolution <= wanted]
        return candidates[-1] if candidates else self._resolutions[0]

    def coarser_or_equal(self, resolution: int) -> Sequence[int]:
        """The served resolutions not finer than ``resolution``, finest first."""
        return tuple(value for value in reversed(self._resolutions) if value <= resolution)

    @staticmethod
    def cluster_resolution(zoom: int) -> int:
        """The H3 resolution point clusters are built at: ``clamp(zoom - 3, 2, 9)``.

        Clusters only ever contain non-sensitive public points.
        """
        return max(MIN_CLUSTER_RESOLUTION, min(MAX_CLUSTER_RESOLUTION, zoom - CLUSTER_ZOOM_OFFSET))

    @staticmethod
    def may_show_point(species: SensitivityAware | None) -> bool:
        """Whether an observation of ``species`` may be shown as a point (or card).

        Unknown species fail closed.
        """
        return species is not None and not species.is_location_sensitive

    @staticmethod
    def habitat_flag(species: SensitivityAware, *, in_habitat: bool) -> bool | None:
        """The ``in_habitat`` value shown for ``species``: ``None`` for a sensitive
        species (its habitat is never consulted or revealed)."""
        if species.is_location_sensitive:
            return None
        return in_habitat
