"""Real API server processes for tests: ``uvicorn app.main:app`` on a free local port.

Used by the load test (``tests/integration/perf/test_feed_load.py``), the
two-process WebSocket tests and the Phase 4 end-to-end scenario.
:func:`server_environment` is the test environment (database, Redis and
broker inherited from ``tests/conftest.py``) plus the session's object
storage; callers add their own settings with ``environment=``.
"""

from __future__ import annotations

import contextlib
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import httpx
import pytest

from app.core.config import Settings

BACKEND_DIR: Final = Path(__file__).resolve().parents[1]
STARTUP_TIMEOUT_SECONDS: Final = 60.0
SHUTDOWN_TIMEOUT_SECONDS: Final = 30.0


def free_port() -> int:
    """A TCP port on 127.0.0.1 that was free a moment ago."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


def server_environment(settings: Settings) -> dict[str, str]:
    """The test environment plus the session's object storage of ``settings``."""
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
def uvicorn_server(
    settings: Settings,
    log_path: Path,
    *,
    workers: int = 1,
    extra_args: Sequence[str] = (),
    environment: Mapping[str, str] | None = None,
) -> Iterator[Server]:
    """``uvicorn app.main:app --workers <workers>`` on a free local port.

    Yields once the liveness probe answers and every worker logged its
    start-up; stops the whole process group afterwards (SIGTERM, then SIGKILL
    after :data:`SHUTDOWN_TIMEOUT_SECONDS`). ``environment`` is added to
    :func:`server_environment`; ``extra_args`` to the command line.
    """
    port = free_port()
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "127.0.0.1",
        f"--port={port}",
        f"--workers={workers}",
        "--no-access-log",
        "--log-level=warning",
        # In-flight requests are cancelled 5 s after the stop signal, so their database
        # connections are gone before the test truncates the tables.
        "--timeout-graceful-shutdown=5",
        *extra_args,
    ]
    env = {**server_environment(settings), **(environment or {})}
    with log_path.open("wb") as log:
        # A session of its own, so the worker processes can be stopped with it.
        process = subprocess.Popen(  # noqa: S603 - fixed command, no shell
            command,
            cwd=BACKEND_DIR,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_until_live(process, base_url, log_path, workers=workers)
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


def _wait_until_live(
    process: subprocess.Popen[bytes], base_url: str, log_path: Path, *, workers: int
) -> None:
    """Until the liveness probe answers AND every worker logged its start-up: the
    probe alone answers as soon as the first worker serves."""
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    with httpx.Client(trust_env=False, timeout=2) as probe:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                pytest.fail(f"uvicorn exited with {process.returncode}:\n{log_path.read_text()}")
            with contextlib.suppress(httpx.HTTPError):
                live = probe.get(f"{base_url}/health/live").status_code == 200
                started = log_path.read_text(errors="replace").count("api_started")
                if live and started >= workers:
                    return
            time.sleep(0.2)
    pytest.fail(
        f"uvicorn did not start within {STARTUP_TIMEOUT_SECONDS} s:\n{log_path.read_text()}"
    )
