"""An API process serves with ``http.gc_thresholds`` and restores the collector's
previous thresholds when its lifespan ends."""

from __future__ import annotations

import gc

import pytest
from asgi_lifespan import LifespanManager

from app.core.config import HttpSettings, Settings
from app.main import create_app


@pytest.mark.parametrize("thresholds", [(10_000, 20, 20), (40_000, 15, 30), None])
async def test_the_lifespan_applies_and_restores_the_gc_thresholds(
    api_settings: Settings,
    clean_database: None,
    flush_redis: None,
    thresholds: tuple[int, int, int] | None,
) -> None:
    settings = api_settings.model_copy(update={"http": HttpSettings(gc_thresholds=thresholds)})
    before = gc.get_threshold()

    async with LifespanManager(create_app(settings)):
        assert gc.get_threshold() == (thresholds or before)
        assert gc.isenabled()

    assert gc.get_threshold() == before
