"""Spatial constants shared by settings, models and (from Phase 2) services.

Kept free of imports so that both ``app.core.config`` and the ORM models can
use them without import cycles.
"""

from __future__ import annotations

SRID_WGS84 = 4326

H3_MAX_RESOLUTION = 15

# Coarsest H3 resolution a location-sensitive (endemic / protected /
# threatened) observation may be stored or aggregated at. Res 6 cells average
# ~36 km^2 (~3.7 km edge). The same bound is enforced by CHECK constraints on
# ``observations`` and ``heatmap_cells`` and by ``GeoSettings`` validation,
# so a configuration change can never publish finer cells for such species.
MAX_SENSITIVE_H3_RESOLUTION = 6
