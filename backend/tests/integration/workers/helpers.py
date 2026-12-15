"""Worker processes and broker helpers for the worker integration tests."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from celery import Celery
from kombu import Connection

from app.workers.celery_app import DEAD_LETTER_QUEUE

BACKEND_DIR = Path(__file__).resolve().parents[3]

# The tasks of ``prefork_tasks.py``. That module must never be imported by
# the pytest process: an embedded worker there would run them (and the
# os._exit one would kill pytest), and ``send_task`` would stamp the pytest
# process's time limits on their messages, overriding the worker's.
PREFORK_TASKS_MODULE = "tests.integration.workers.prefork_tasks"
HANG_TASK_NAME = "circuif.tests.hang_past_hard_limit"
EXIT_TASK_NAME = "circuif.tests.exit_worker_process"
_STARTUP_TIMEOUT_SECONDS = 60
_SHUTDOWN_TIMEOUT_SECONDS = 30


@dataclass(frozen=True, slots=True)
class WorkerProcess:
    """A ``celery worker`` running in a subprocess."""

    process: subprocess.Popen[bytes]
    nodename: str
    log_path: Path

    def log(self) -> str:
        return self.log_path.read_text(errors="replace")

    def is_running(self) -> bool:
        return self.process.poll() is None


@contextmanager
def run_worker(
    app: Celery,
    log_dir: Path,
    *,
    env: Mapping[str, str] | None = None,
    include: Sequence[str] = (),
    queues: Sequence[str] = (),
    pool: str = "prefork",
) -> Iterator[WorkerProcess]:
    """Run the production worker command (``app.workers.celery_app``) until exit.

    The subprocess inherits the test environment (``tests/conftest.py`` set
    the broker, Redis and database URLs) plus ``env``; ``include`` names
    extra task modules, importable from the backend directory, and
    ``queues`` restricts the consumed queues like ``-Q``. Yields once the
    worker answers a ping through the broker, i.e. consumes its queues.
    """
    nodename = f"circuif-test-{uuid.uuid4().hex[:8]}@{socket.gethostname()}"
    log_path = log_dir / f"{nodename.partition('@')[0]}.log"
    pythonpath = os.pathsep.join(filter(None, [str(BACKEND_DIR), os.environ.get("PYTHONPATH")]))
    command = [
        sys.executable,
        "-m",
        "celery",
        "--app",
        "app.workers.celery_app:celery_app",
        "worker",
        f"--pool={pool}",
        "--concurrency=1",
        f"--hostname={nodename}",
        "--without-mingle",
        "--without-gossip",
        "--without-heartbeat",
        "--loglevel=INFO",
        *(f"--include={module}" for module in include),
        *([f"--queues={','.join(queues)}"] if queues else []),
    ]
    with log_path.open("wb") as log:
        # A session of its own, so the pool children can be killed with it.
        process = subprocess.Popen(  # noqa: S603 - fixed command, no shell
            command,
            cwd=BACKEND_DIR,
            env={**os.environ, "PYTHONPATH": pythonpath, **(env or {})},
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    worker = WorkerProcess(process, nodename, log_path)
    try:
        _wait_until_ready(app, worker)
        yield worker
    finally:
        _stop(app, worker)


def _wait_until_ready(app: Celery, worker: WorkerProcess) -> None:
    deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if not worker.is_running():
            pytest.fail(f"the worker exited with {worker.process.returncode}:\n{worker.log()}")
        if app.control.ping(destination=[worker.nodename], timeout=0.5):
            return
    pytest.fail(
        f"the worker did not answer a ping within {_STARTUP_TIMEOUT_SECONDS} s:\n{worker.log()}"
    )


def _stop(app: Celery, worker: WorkerProcess) -> None:
    # A warm shutdown through the broker: the worker acts on it at once,
    # whereas after SIGTERM its event loop may sleep up to 10 s until the next
    # timer fires. Whatever is left after the grace period (a stuck pool
    # child, say) is killed with the whole session.
    if worker.is_running():
        app.control.shutdown(destination=[worker.nodename])
        with suppress(subprocess.TimeoutExpired):
            worker.process.wait(_SHUTDOWN_TIMEOUT_SECONDS)
    with suppress(ProcessLookupError):
        os.killpg(worker.process.pid, signal.SIGKILL)
    worker.process.wait()


def take_dead_letter(connection: Connection, task_id: str, timeout: float) -> dict[str, Any] | None:
    """Wait for the dead letter of ``task_id``; ack it and return its headers.

    Dead letters of other tasks (earlier runs, other tests) are put back.
    Returns ``None`` if none arrives within ``timeout`` seconds.
    """
    found: dict[str, Any] | None = None
    foreign = []
    with connection.channel() as channel:
        dead_letters = DEAD_LETTER_QUEUE(channel)
        # Workers declare it as well; declaring here keeps get() from failing
        # with NOT_FOUND before a worker connected for the first time.
        dead_letters.declare()
        deadline = time.monotonic() + timeout
        while found is None and time.monotonic() < deadline:
            message = dead_letters.get(no_ack=False)
            if message is None:
                time.sleep(0.1)
            elif message.headers.get("id") == task_id:
                found = dict(message.headers)
                message.ack()
            else:
                foreign.append(message)
        for message in foreign:
            message.requeue()
    return found


def contains_dead_letter(connection: Connection, task_id: str) -> bool:
    """Whether ``circuif.dead_letter`` holds a message of ``task_id`` right now."""
    with connection.channel() as channel:
        dead_letters = DEAD_LETTER_QUEUE(channel)
        dead_letters.declare()
        seen = []
        found = False
        while (message := dead_letters.get(no_ack=False)) is not None:
            seen.append(message)
            found = found or message.headers.get("id") == task_id
        for message in seen:
            message.requeue()
    return found
