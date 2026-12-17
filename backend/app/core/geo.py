"""Spatial constants and value types shared by settings, models and services.

Kept free of application imports (standard library only) so that both
``app.core.config`` and the ORM models can use them without import cycles.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

SRID_WGS84 = 4326

H3_MAX_RESOLUTION = 15

# Coarsest H3 resolution a location-sensitive (endemic / protected /
# threatened) observation may be stored or aggregated at. Res 6 cells average
# ~36 km^2 (~3.7 km edge). The same bound is enforced by CHECK constraints on
# ``observations`` and ``heatmap_cells`` and by ``GeoSettings`` validation,
# so a configuration change can never publish finer cells for such species.
MAX_SENSITIVE_H3_RESOLUTION = 6

# The resolutions a heatmap contribution stores its cell at
# (``heatmap_contributions.cell_r4/_r5/_r6``); ``GeoSettings.heatmap_h3_resolutions``
# is a subset of them.
HEATMAP_H3_RESOLUTIONS: Final = (4, 5, 6)
# The resolution of the "discoverable here" ranking (and of the ``near``
# parameter's coarsest accepted cell); always aggregated.
DISCOVERABLE_H3_RESOLUTION: Final = 5


@dataclass(frozen=True, slots=True)
class PublicPoint:
    """A position that may be shown to other users: an exact public point, the
    centre of a generalised cell, or the centre of a client's ``near`` cell.

    Never a raw observation point (those stay in the observations module).
    """

    latitude: float
    longitude: float


@dataclass(frozen=True, slots=True)
class BBox:
    """A WGS84 map viewport (``min_lon < max_lon``, ``min_lat < max_lat``).

    Built by :func:`app.core.public_read.parse_bbox`, which validates the
    ranges; a viewport never crosses the antimeridian.
    """

    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float
