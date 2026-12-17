"""Spec 3.4 load target: 500 concurrent users read the feed and the map (contract 15.12).

The real application runs as in production, ``uvicorn app.main:app --workers N``
(``N = min(4, CPU count)``), on the test database and Redis, over the data set
of :mod:`tests.integration.perf.seed` with 500 viewers who each follow 150
authors (exactly one of them a celebrity). 500 simulated users, each with its
own access token and its own keep-alive connection (500 connections in all;
one ``httpx.AsyncClient`` per user, see :data:`CONNECTION_PER_USER`). Each user
loops over {home feed first page, its next page, explore, map points,
heatmap} with a uniform 3-5 s think time before every request. The users
start once every server worker has started; the first 10 s are a warm-up
(cold timelines and caches), and every request STARTED in the following 60 s
is measured with its full duration (requests still running at the end are
awaited, so the slowest ones are never left out).

Correctness is asserted unconditionally, warm-up included: every response is
a 200 (no 4xx/5xx, no client timeout or connection error) and the server
logged no error (an unhandled exception, a pool timeout). Then the targets:
p95 at most 500 ms for the feed and map reads and 1500 ms for the heatmap
(FOG-1), and a throughput of at least :data:`MIN_THROUGHPUT_RPS` (every user
served at the target latency: one request per think time plus 500 ms).
p50/p95/max per kind, the request count and the throughput are recorded as
JUnit test-suite properties (``load_<kind>_<stat>``, ``load_throughput_rps``)
and printed, with where the CPU went during the measurement
(:mod:`tests.integration.perf.cpu`): the cores kept busy by the server's
processes, PostgreSQL, Redis, the load generator and the whole machine
(``load_cpu_cores_<part>``) and the server's CPU per request
(``load_server_cpu_ms_per_request``).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import random
import re
import signal
import socket
import ssl
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import httpx
import pytest

from app.core.config import Settings
from tests.integration.perf import cpu
from tests.integration.perf.conftest import PERF_REQUESTS_PER_WINDOW
from tests.integration.perf.latency import (
    FEED_AND_MAP_P95_MS,
    LatencyLog,
    missed_targets,
    report,
)
from tests.integration.perf.seed import (
    HEAT_AREA,
    POINTS_AREA,
    SEED,
    PerfWorld,
    bearer_headers,
    celebrity_threshold,
    random_bboxes,
)
from tests.integration.perf.test_latency import BBOXES_PER_ZOOM, HEATMAP_ZOOMS, POINT_ZOOMS

pytestmark = pytest.mark.slow

USERS: Final = 500
WARM_UP_SECONDS: Final = 10.0
MEASURE_SECONDS: Final = 60.0
THINK_TIME_SECONDS: Final = (3.0, 5.0)
WORKERS: Final = min(4, os.cpu_count() or 1)
# Database connections per server process: 4 workers x 20 stay below max_connections (100).
SERVER_POOL_SIZE: Final = 10
SERVER_MAX_OVERFLOW: Final = 10
STARTUP_TIMEOUT_SECONDS: Final = 60.0
SHUTDOWN_TIMEOUT_SECONDS: Final = 30.0
REQUEST_TIMEOUT_SECONDS: Final = 30.0
# Server-side idle timeout of a keep-alive connection, well above the think time.
KEEP_ALIVE_SECONDS: Final = 75
# Every user served at the target latency: one request per (longest think time + 500 ms).
MIN_THROUGHPUT_RPS: Final = round(USERS / (THINK_TIME_SECONDS[1] + FEED_AND_MAP_P95_MS / 1000), 1)
# Log lines of the server at level error or above (structlog's console renderer).
SERVER_ERROR_LINE: Final = re.compile(r"\[(error|critical)\s*\]")
# One keep-alive connection per simulated user (500 in all), each in its own client. The
# contract's single client with a 500-connection pool measures the generator instead of
# the server: httpcore scans its whole pool on every request, the generator then needs
# ~0.75 of a core (0.09 with a client per user) and even the cheap heatmap reads wait
# 7.5 s at p95 inside the generator (0.27 s with a client per user).
CONNECTION_PER_USER: Final = httpx.Limits(max_connections=1, max_keepalive_connections=1)
KINDS: Final = ("home_first_page", "home_next_page", "explore", "map_points", "heatmap")
BACKEND_DIR: Final = Path(__file__).resolve().parents[3]
API: Final = "/api/v1"


@pytest.fixture
def viewer_count() -> int:
    return USERS


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


def server_environment(settings: Settings) -> dict[str, str]:
    """The test environment (database, Redis, broker: inherited from ``tests/conftest.py``)
    plus the session's buckets and the perf settings of the API under test."""
    storage = settings.storage
    assert storage.endpoint_url is not None
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            filter(None, [str(BACKEND_DIR), os.environ.get("PYTHONPATH")])
        ),
        "CIRCUIF_STORAGE__ENDPOINT_URL": storage.endpoint_url,
        "CIRCUIF_STORAGE__REGION": storage.region,
        "CIRCUIF_STORAGE__ACCESS_KEY": storage.access_key.get_secret_value(),
        "CIRCUIF_STORAGE__SECRET_KEY": storage.secret_key.get_secret_value(),
        "CIRCUIF_STORAGE__ORIGINALS_BUCKET": storage.originals_bucket,
        "CIRCUIF_STORAGE__PUBLIC_BUCKET": storage.public_bucket,
        "CIRCUIF_MAP__REQUESTS_PER_WINDOW": str(PERF_REQUESTS_PER_WINDOW),
        "CIRCUIF_FEED__CELEBRITY_FOLLOWER_THRESHOLD": str(celebrity_threshold(USERS)),
        "CIRCUIF_DATABASE__POOL_SIZE": str(SERVER_POOL_SIZE),
        "CIRCUIF_DATABASE__MAX_OVERFLOW": str(SERVER_MAX_OVERFLOW),
        "CIRCUIF_OUTBOX__KICK_ON_COMMIT": "false",
    }
    if storage.presign_endpoint_url is not None:
        environment["CIRCUIF_STORAGE__PRESIGN_ENDPOINT_URL"] = storage.presign_endpoint_url
    return environment


@dataclass(frozen=True, slots=True)
class Server:
    """A running server: its base URL and its process group (the master and its workers)."""

    base_url: str
    process_group: int


@contextlib.contextmanager
def uvicorn_server(settings: Settings, log_path: Path) -> Iterator[Server]:
    """``uvicorn app.main:app --workers N`` on a free local port; yields it once the
    liveness probe answers."""
    port = free_port()
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "127.0.0.1",
        f"--port={port}",
        f"--workers={WORKERS}",
        "--no-access-log",
        "--log-level=warning",
        # In-flight requests are cancelled 5 s after the stop signal, so their database
        # connections are gone before the test truncates the tables.
        "--timeout-graceful-shutdown=5",
        # A user's connection idles up to THINK_TIME_SECONDS between requests:
        # uvicorn's default idle timeout (5 s) would race the client reusing it.
        f"--timeout-keep-alive={KEEP_ALIVE_SECONDS}",
    ]
    with log_path.open("wb") as log:
        # A session of its own, so the worker processes can be stopped with it.
        process = subprocess.Popen(  # noqa: S603 - fixed command, no shell
            command,
            cwd=BACKEND_DIR,
            env=server_environment(settings),
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_until_live(process, base_url, log_path)
        # start_new_session: the master leads a new process group, which its workers join.
        yield Server(base_url=base_url, process_group=process.pid)
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(SHUTDOWN_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def _wait_until_live(process: subprocess.Popen[bytes], base_url: str, log_path: Path) -> None:
    """Until the liveness probe answers AND every worker logged its start-up: the
    probe alone answers as soon as the first worker serves, and users started then
    would meet one worker where the measurement assumes all of them."""
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    with httpx.Client(trust_env=False, timeout=2) as probe:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                pytest.fail(f"uvicorn exited with {process.returncode}:\n{log_path.read_text()}")
            with contextlib.suppress(httpx.HTTPError):
                live = probe.get(f"{base_url}/health/live").status_code == 200
                started = log_path.read_text(errors="replace").count("api_started")
                if live and started >= WORKERS:
                    return
            time.sleep(0.2)
    pytest.fail(
        f"uvicorn did not start within {STARTUP_TIMEOUT_SECONDS} s:\n{log_path.read_text()}"
    )


@dataclass(frozen=True, slots=True)
class Failure:
    """A request that did not answer 200: when it started (seconds after the users
    did), its kind and its status (599: no HTTP answer, e.g. a timeout)."""

    started_after_seconds: float
    kind: str
    status: int
    detail: str


class LoadRun:
    """The simulated users and what they measured (see the module docstring)."""

    def __init__(
        self,
        *,
        points: list[tuple[int, str]],
        heat: list[tuple[int, str]],
        begin: float,
        measure_from: float,
        measure_until: float,
    ) -> None:
        self._points = points
        self._heat = heat
        self._begin = begin
        self._measure_from = measure_from
        self._measure_until = measure_until
        self.log = LatencyLog()
        self.failures: list[Failure] = []
        self.warm_up_requests = 0

    async def _request(
        self,
        http: httpx.AsyncClient,
        kind: str,
        path: str,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response | None:
        """One request. A request STARTED in the measurement window is measured with
        its full duration; every non-200 answer, in any phase, is a failure."""
        started = time.monotonic()
        response: httpx.Response | None = None
        detail = ""
        try:
            response = await http.get(f"{API}{path}", params=params)
        except httpx.HTTPError as error:
            status, detail = 599, type(error).__name__
        else:
            status = response.status_code
            if status != 200:
                detail = response.text[:300]
        finished = time.monotonic()
        if status != 200:
            self.failures.append(Failure(round(started - self._begin, 2), kind, status, detail))
        if self._measure_from <= started < self._measure_until:
            self.log.add(kind, finished - started, status)
        else:
            self.warm_up_requests += 1
        return response

    async def user(self, index: int, http: httpx.AsyncClient) -> None:
        """One user with its own connection (``http``): the five reads in a loop, a
        think time before each, until the end of the measurement."""
        await self._loop(http, random.Random(SEED + index))

    async def _loop(self, http: httpx.AsyncClient, rng: random.Random) -> None:
        cursor: str | None = None
        step = 0
        while True:
            await asyncio.sleep(rng.uniform(*THINK_TIME_SECONDS))
            if time.monotonic() >= self._measure_until:
                return
            kind = KINDS[step % len(KINDS)]
            step += 1
            if kind == "home_first_page":
                response = await self._request(http, kind, "/feed")
                cursor = None
                if response is not None and response.status_code == 200:
                    cursor = response.json().get("next_cursor")
            elif kind == "home_next_page":
                if cursor is not None:
                    await self._request(http, kind, "/feed", {"cursor": cursor})
            elif kind == "explore":
                await self._request(http, kind, "/feed/explore")
            elif kind == "map_points":
                zoom, box = rng.choice(self._points)
                await self._request(http, kind, "/map/observations", {"bbox": box, "zoom": zoom})
            else:
                zoom, box = rng.choice(self._heat)
                await self._request(http, kind, "/map/heatmap", {"bbox": box, "zoom": zoom})


async def test_500_concurrent_users_read_the_feed_and_the_map_within_the_targets(
    world: PerfWorld,
    api_settings: Settings,
    tmp_path: Path,
    record_testsuite_property: Callable[[str, object], None],
) -> None:
    assert len(world.viewer_ids) == USERS
    headers = {
        user_id: bearer_headers(api_settings.security, user_id) for user_id in world.viewer_ids
    }
    rng = random.Random(SEED)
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
    with uvicorn_server(api_settings, tmp_path / "uvicorn.log") as server:
        async with contextlib.AsyncExitStack() as clients:
            # Built before the clock starts, sharing one TLS context (the requests are
            # plain HTTP): each client would otherwise load the CA store, ~16 ms of
            # blocking CPU, i.e. 8 s of a stalled load generator at the start.
            tls = ssl.create_default_context()
            users = [
                await clients.enter_async_context(
                    httpx.AsyncClient(
                        base_url=server.base_url,
                        headers=headers[user_id],
                        limits=CONNECTION_PER_USER,
                        timeout=REQUEST_TIMEOUT_SECONDS,
                        trust_env=False,
                        verify=tls,
                    )
                )
                for user_id in world.viewer_ids
            ]
            begin = time.monotonic()
            measure_from = begin + WARM_UP_SECONDS
            measure_until = measure_from + MEASURE_SECONDS
            run = LoadRun(
                points=points,
                heat=heat,
                begin=begin,
                measure_from=measure_from,
                measure_until=measure_until,
            )
            cores, _ = await asyncio.gather(
                measure_cpu(server.process_group, measure_from, measure_until),
                asyncio.gather(*(run.user(index, http) for index, http in enumerate(users))),
            )
        server_log = (tmp_path / "uvicorn.log").read_text(errors="replace")

    # Correctness first, warm-up included, whatever the latency: no failed request and
    # no error in the server's log (an unhandled exception, a pool timeout, ...).
    server_errors = [line for line in server_log.splitlines() if SERVER_ERROR_LINE.search(line)]
    assert not run.failures, (
        f"{len(run.failures)} requests did not answer 200 "
        f"(first ones: {run.failures[:10]}); server errors: {server_errors[:5]}"
    )
    assert not server_errors, f"the server logged {len(server_errors)} errors: {server_errors[:5]}"

    log = run.log
    summaries = log.summaries()
    throughput = round(log.total / MEASURE_SECONDS, 1)
    usage: dict[str, object] = {f"cpu_cores_{part}": value for part, value in cores.items()}
    if cores:
        usage["server_cpu_ms_per_request"] = round(
            cores["server"] * MEASURE_SECONDS * 1000 / max(log.total, 1), 1
        )
    print(
        "\n"
        + report(
            summaries,
            record_testsuite_property,
            prefix="load",
            extra={
                "users": USERS,
                "server_workers": WORKERS,
                "cpu_count": os.cpu_count(),
                "requests": log.total,
                "warm_up_requests": run.warm_up_requests,
                "measured_seconds": MEASURE_SECONDS,
                "throughput_rps": throughput,
                "min_throughput_rps": MIN_THROUGHPUT_RPS,
                **usage,
            },
        )
    )
    assert {summary.kind for summary in summaries} == set(KINDS)
    missed = missed_targets(summaries)
    if throughput < MIN_THROUGHPUT_RPS:
        missed.append(f"throughput {throughput} requests/s < {MIN_THROUGHPUT_RPS} requests/s")
    assert not missed, (
        "spec 3.4 / FOG-1 load targets missed: "
        + "; ".join(missed)
        + f" (CPU cores busy: {cores} of {os.cpu_count()})"
    )


async def measure_cpu(
    server_group: int, measure_from: float, measure_until: float
) -> dict[str, float]:
    """The cores each part kept busy during the measurement (empty without ``/proc``)."""
    if not cpu.AVAILABLE:
        return {}
    await asyncio.sleep(max(0.0, measure_from - time.monotonic()))
    start = cpu.sample(server_group)
    await asyncio.sleep(max(0.0, measure_until - time.monotonic()))
    return cpu.cores_used(start, cpu.sample(server_group))
