"""The feed ranking is built and validated when the application starts.

A weight that names no registered score feature, or a feature plugin that
cannot be loaded, passes settings validation; the application must refuse to
start with it instead of answering every feed request with a 500.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager

from app.core.config import Settings
from app.core.plugins import PluginLoadError
from app.main import create_app
from app.modules.feed import router as feed_router
from app.modules.feed.scorer import FeedScorer, build_scorer
from tests.integration.feed.helpers import EXPLORE_API

UNREGISTERED_WEIGHTS: dict[str, Any] = {"weights": {"recency": 0.4, "affinity": 0.6}}
MISSING_PLUGIN: dict[str, Any] = {
    "feature_plugins": ["tests.integration.feed.no_such_module:Feature"]
}


@pytest.mark.parametrize("feed_overrides", [UNREGISTERED_WEIGHTS])
async def test_weights_naming_no_registered_feature_abort_the_start_up(
    api_settings: Settings, clean_database: None, flush_redis: None
) -> None:
    application = create_app(api_settings)

    with pytest.raises(ValueError, match="unregistered score features: recency"):
        async with LifespanManager(application):
            pytest.fail("the application started with unregistered feed weights")


@pytest.mark.parametrize("feed_overrides", [MISSING_PLUGIN])
async def test_a_feature_plugin_that_cannot_be_loaded_aborts_the_start_up(
    api_settings: Settings, clean_database: None, flush_redis: None
) -> None:
    application = create_app(api_settings)

    with pytest.raises(PluginLoadError):
        async with LifespanManager(application):
            pytest.fail("the application started with a broken feed feature plugin")


async def test_the_scorer_is_built_once_at_start_up(
    api_settings: Settings,
    clean_database: None,
    flush_redis: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: list[Settings] = []

    def counting_build(settings: Settings) -> FeedScorer:
        built.append(settings)
        return build_scorer(settings)

    monkeypatch.setattr(feed_router, "build_scorer", counting_build)
    application = create_app(api_settings)

    async with LifespanManager(application):
        # Built before any request, then reused by every request.
        assert built == [api_settings]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://test"
        ) as client:
            for _ in range(2):
                response = await client.get(EXPLORE_API)
                assert response.status_code == 200, response.text
        assert built == [api_settings]
