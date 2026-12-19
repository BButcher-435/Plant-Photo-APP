"""The default public read limits are kept here (contract 15.12, split by 16.3).

The perf tests raise ``map.requests_per_window`` and
``feed.requests_per_window``; this test keeps the defaults (240 map reads
and 120 feed reads per 60 s per client) and asserts that each router has a
budget of its own: once the map budget is spent the map answers 429
``rate_limited`` with ``Retry-After`` while the feed still answers, and
then the feed's own budget runs out the same way.
"""

from __future__ import annotations

from typing import Final

import httpx
import pytest

from app.core.config import FeedSettings, MapSettings, Settings

pytestmark = pytest.mark.slow

API: Final = "/api/v1"
VIEWPORT: Final = "27.20,38.45,27.80,38.80"
HEATMAP_PARAMS: Final[dict[str, str | int]] = {"bbox": VIEWPORT, "zoom": 8}


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    """The default read limits (the perf conftest raised them)."""
    return api_settings.model_copy(update={"map": MapSettings(), "feed": FeedSettings()})


def _assert_limited(response: httpx.Response, window_seconds: int) -> None:
    assert response.status_code == 429, response.text
    assert response.json()["code"] == "rate_limited"
    assert 1 <= int(response.headers["retry-after"]) <= window_seconds


async def test_the_default_map_and_feed_read_limits_answer_429_separately(
    client: httpx.AsyncClient, api_settings: Settings
) -> None:
    map_budget = api_settings.map.requests_per_window
    feed_budget = api_settings.feed.requests_per_window
    assert (map_budget, feed_budget) == (
        MapSettings().requests_per_window,
        FeedSettings().requests_per_window,
    )
    for index in range(map_budget):
        response = await client.get(f"{API}/map/heatmap", params=HEATMAP_PARAMS)
        assert response.status_code == 200, (index, response.text)
    _assert_limited(
        await client.get(f"{API}/map/heatmap", params=HEATMAP_PARAMS),
        api_settings.map.window_seconds,
    )

    for index in range(feed_budget):
        response = await client.get(f"{API}/feed/explore")
        assert response.status_code == 200, (index, response.text)
    _assert_limited(await client.get(f"{API}/feed/explore"), api_settings.feed.window_seconds)
