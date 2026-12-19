"""Overload answers 503 with ``Retry-After``, never 500.

* A request that finds no free database connection within
  ``database.pool_timeout_seconds`` is 503 ``service_unavailable`` (a warning
  in the log, not an unhandled exception).
* Beyond ``http.max_in_flight_requests`` requests at once, a process answers
  503 ``overloaded`` at once; health probes are never refused.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx
import pytest
import sqlalchemy as sa

from app.core.config import HttpSettings, Settings
from app.core.db import db
from app.modules.map import service as map_service

EXPLORE: str = "/api/v1/feed/explore"
HEATMAP_PARAMS: dict[str, Any] = {"bbox": "27.20,38.45,27.80,38.80", "zoom": 8}


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    """One pooled connection, a short pool timeout, two requests at once."""
    return api_settings.model_copy(
        update={
            "database": api_settings.database.model_copy(
                update={"pool_size": 1, "max_overflow": 0, "pool_timeout_seconds": 0.2}
            ),
            "http": HttpSettings(max_in_flight_requests=2, retry_after_seconds=4),
        }
    )


async def test_no_free_database_connection_is_503_with_retry_after(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    async with db.engine.connect() as held:
        # The pool's only connection is taken: the request cannot get one.
        await held.execute(sa.text("SELECT 1"))
        response = await client.get(EXPLORE)
    after = await client.get(EXPLORE)

    assert response.status_code == 503, response.text
    assert response.headers["retry-after"] == "4"
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert (body["code"], body["retry_after"]) == ("service_unavailable", 4)
    assert after.status_code == 200, after.text
    messages = [record.getMessage() for record in caplog.records]
    assert any("database_pool_exhausted" in message for message in messages)
    assert not any("unhandled_exception" in message for message in messages)


async def test_requests_beyond_the_in_flight_cap_are_shed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = asyncio.Event()
    entered: list[int] = []
    both_in = asyncio.Event()
    original = map_service.heatmap

    async def held_heatmap(*args: Any, **kwargs: Any) -> Any:
        entered.append(1)
        if len(entered) == 2:
            both_in.set()
        await release.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(map_service, "heatmap", held_heatmap)
    held = [
        asyncio.create_task(client.get("/api/v1/map/heatmap", params=HEATMAP_PARAMS))
        for _ in range(2)
    ]
    await both_in.wait()
    shed = await client.get(EXPLORE)
    health = await client.get("/health/live")
    release.set()
    answered = await asyncio.gather(*held)
    after = await client.get(EXPLORE)

    assert shed.status_code == 503, shed.text
    assert shed.headers["retry-after"] == "4"
    assert shed.json()["code"] == "overloaded"
    assert health.status_code == 200
    assert [response.status_code for response in answered] == [200, 200]
    assert after.status_code == 200
