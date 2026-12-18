"""Fixtures of the map integration tests.

``map_deps`` runs the ``map`` consumer against the process-wide database
(``worker_resources`` initialises it unless the running ``app`` already
did). ``fast_security`` creates accounts with cheap Argon2 parameters.
"""

from __future__ import annotations

from typing import Any, Final

import pytest

from app.core.config import SecuritySettings, Settings
from app.core.db import db
from app.modules.map.consumers import MapDeps

FAST_ARGON2: Final[dict[str, Any]] = {
    "argon2_time_cost": 1,
    "argon2_memory_cost_kib": 8 * 1024,
    "argon2_parallelism": 1,
}


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    return api_settings.model_copy(
        update={"security": api_settings.security.model_copy(update=FAST_ARGON2)}
    )


@pytest.fixture
def fast_security(api_settings: Settings) -> SecuritySettings:
    return api_settings.security


@pytest.fixture
def map_deps(worker_resources: Settings) -> MapDeps:
    return MapDeps(session_factory=db.sessionmaker, settings=worker_resources)
