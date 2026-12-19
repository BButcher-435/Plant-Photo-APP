"""Latency of the cached feed and map reads under concurrency (contract sections 12, 15.12).

The data set of :mod:`tests.integration.perf.seed` (observation, photo and
note posts, contract 15.13) is read through the ASGI app in process by 20
concurrent tasks. Each task runs :data:`ROUNDS` rounds
of the five reads, i.e. 200 requests of every kind: the viewer's home feed
(first page), its next page (with the first page's cursor), the explore
feed, the map points and the heatmap (both over 50 random viewports per zoom
level of the seeded area, their tile caches warmed up first: the "cached"
reads). Every response must be 200. p50/p95/max of every kind are recorded as
JUnit test-suite properties (``asgi_<kind>_<stat>``) and printed, with the
throughput and the CPU this process (application and client) used per request
(``asgi_process_cpu_ms_per_request``).

Targets (FOG-1), hard assertions for every kind: p95 at most 500 ms for the
feed and map reads and 1500 ms for the heatmap. The application and the
client share one event loop and the 20 tasks send without think time, so
the loop never idles and every request waits for the CPU slices of the
others: the latencies measure the CPU cost of the read paths (about 20
times the CPU of an average request), which makes the test a guard against
regressions of the read paths themselves (an extra query per item, a
ranking where a reused one would do).

The 500-concurrent-user target of spec 3.4 is measured by
``test_feed_load.py`` against the real server (uvicorn workers) and, at
production scale, by the Phase 5 load test.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Callable
from typing import Any, Final

import httpx
import pytest

from app.core.config import Settings
from tests.integration.perf.latency import LatencyLog, missed_targets, report
from tests.integration.perf.seed import (
    HEAT_AREA,
    POINTS_AREA,
    SEED,
    PerfWorld,
    bearer_headers,
    random_bboxes,
)

pytestmark = pytest.mark.slow

API: Final = "/api/v1"
CONCURRENCY: Final = 20
# Rounds of the five reads per task: 200 requests of every kind per task.
ROUNDS: Final = 200
BBOXES_PER_ZOOM: Final = 50
POINT_ZOOMS: Final = (11, 12, 13, 14, 15)
HEATMAP_ZOOMS: Final = (6, 7, 8, 9, 10)
KINDS: Final = ("home_first_page", "home_next_page", "explore", "map_points", "heatmap")
Viewports = list[tuple[int, str]]


def viewports(rng: random.Random) -> tuple[Viewports, Viewports]:
    """50 random viewports per zoom level: (map points, heatmap)."""
    points = [
        (zoom, box)
        for zoom in POINT_ZOOMS
        for box in random_bboxes(rng, POINTS_AREA, zoom, BBOXES_PER_ZOOM)
    ]
    heat = [
        (zoom, box)
        for zoom in HEATMAP_ZOOMS
        for box in random_bboxes(rng, HEAT_AREA, zoom, BBOXES_PER_ZOOM)
    ]
    return points, heat


async def warm_up(
    client: httpx.AsyncClient, headers: dict[str, str], points: Viewports, heat: Viewports
) -> None:
    """Fill the map tile caches and the viewer's timelines (not measured)."""
    kinds: set[str] = set()
    for path in ("/feed", "/feed/explore"):
        response = await client.get(f"{API}{path}", headers=headers)
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        assert items, path
        kinds.update(item["post"]["kind"] for item in items)
        for item in items:
            # Post photos are private: every URL is presigned (contract 15.2).
            assert all("X-Amz-Signature=" in media["thumb_url"] for media in item["media"])
    # The feeds mix observation, photo and note posts (contract 15.13).
    assert kinds == {"observation", "photo", "note"}, kinds
    for zoom, box in points:
        response = await client.get(f"{API}/map/observations", params={"bbox": box, "zoom": zoom})
        assert response.status_code == 200, response.text
    for zoom, box in heat:
        response = await client.get(f"{API}/map/heatmap", params={"bbox": box, "zoom": zoom})
        assert response.status_code == 200, response.text


async def run_task(
    client: httpx.AsyncClient,
    headers_for: Callable[[], dict[str, str]],
    log: LatencyLog,
    *,
    index: int,
    points: Viewports,
    heat: Viewports,
) -> None:
    """One task: :data:`ROUNDS` rounds of the five reads (a fresh access token per round,
    so a long run never outlives the token lifetime)."""
    rng = random.Random(SEED + index)

    async def timed(
        kind: str, path: str, headers: dict[str, str], params: dict[str, Any] | None = None
    ) -> httpx.Response:
        started = time.perf_counter()
        response = await client.get(f"{API}{path}", params=params, headers=headers)
        log.add(kind, time.perf_counter() - started, response.status_code)
        return response

    for _ in range(ROUNDS):
        headers = headers_for()
        first = await timed("home_first_page", "/feed", headers)
        cursor = first.json().get("next_cursor") if first.status_code == 200 else None
        assert cursor, first.text
        await timed("home_next_page", "/feed", headers, {"cursor": cursor})
        await timed("explore", "/feed/explore", headers)
        zoom, box = rng.choice(points)
        await timed("map_points", "/map/observations", headers, {"bbox": box, "zoom": zoom})
        zoom, box = rng.choice(heat)
        await timed("heatmap", "/map/heatmap", headers, {"bbox": box, "zoom": zoom})


async def test_cached_feed_and_map_reads_meet_the_latency_targets(
    client: httpx.AsyncClient,
    world: PerfWorld,
    api_settings: Settings,
    record_testsuite_property: Callable[[str, object], None],
) -> None:
    assert (world.post_count, world.point_count, world.heatmap_rows) == (2_000, 5_000, 20_000)
    assert (world.photo_posts, world.followers_only_photo_posts, world.note_posts) == (
        1_000,
        450,
        334,
    )
    viewer_id = world.viewer_ids[0]

    def headers_for() -> dict[str, str]:
        return bearer_headers(api_settings.security, viewer_id)

    points, heat = viewports(random.Random(SEED))
    await warm_up(client, headers_for(), points, heat)

    log = LatencyLog()
    started, cpu_started = time.perf_counter(), time.process_time()
    await asyncio.gather(
        *(
            run_task(client, headers_for, log, index=index, points=points, heat=heat)
            for index in range(CONCURRENCY)
        )
    )
    elapsed = time.perf_counter() - started
    cpu_ms_per_request = round((time.process_time() - cpu_started) * 1000 / log.total, 1)
    throughput = round(log.total / elapsed, 1)

    assert log.failures() == {}
    assert {kind: len(values) for kind, values in log.latencies.items()} == {
        kind: CONCURRENCY * ROUNDS for kind in KINDS
    }
    summaries = log.summaries()
    print(
        "\n"
        + report(
            summaries,
            record_testsuite_property,
            prefix="asgi",
            extra={
                "concurrency": CONCURRENCY,
                "requests": log.total,
                "elapsed_seconds": round(elapsed, 2),
                "throughput_rps": throughput,
                "process_cpu_ms_per_request": cpu_ms_per_request,
            },
        )
    )
    missed = missed_targets(summaries)
    assert not missed, (
        "FOG-1 latency targets missed: "
        + "; ".join(missed)
        + f" ({throughput} requests/s, {cpu_ms_per_request} ms of process CPU per request)"
    )
