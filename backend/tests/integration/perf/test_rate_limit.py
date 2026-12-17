"""The shared public read limit keeps its default here (contract 15.12).

The perf tests raise ``map.requests_per_window``; this test keeps the default
(120 per 60 s per client) and asserts that the map and feed reads share one
budget: the request after the budget is spent is a 429 ``rate_limited`` with
``Retry-After``, on either router.
"""

from __future__ import annotations

from typing import Final

import httpx
import pytest

from app.core.config import MapSettings, Settings

pytestmark = pytest.mark.slow

API: Final = "/api/v1"
VIEWPORT: Final = "27.20,38.45,27.80,38.80"
HEATMAP_PARAMS: Final[dict[str, str | int]] = {"bbox": VIEWPORT, "zoom": 8}


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    """The default public read limit (the perf conftest raised it)."""
    return api_settings.model_copy(update={"map": MapSettings()})


async def test_the_default_public_read_limit_answers_429_with_retry_after(
    client: httpx.AsyncClient, api_settings: Settings
) -> None:
    budget = api_settings.map.requests_per_window
    assert budget == MapSettings().requests_per_window
    for index in range(budget):
        path = "/map/heatmap" if index % 2 else "/feed/explore"
        params = HEATMAP_PARAMS if index % 2 else None
        response = await client.get(f"{API}{path}", params=params)
        assert response.status_code == 200, (index, response.text)

    for path, params in (("/map/heatmap", HEATMAP_PARAMS), ("/feed/explore", None)):
        limited = await client.get(f"{API}{path}", params=params)
        assert limited.status_code == 429, (path, limited.text)
        assert limited.json()["code"] == "rate_limited"
        retry_after = int(limited.headers["retry-after"])
        assert 1 <= retry_after <= api_settings.map.window_seconds
