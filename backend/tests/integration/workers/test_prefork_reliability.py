"""Failure handling of a real prefork worker: hard time limits and lost pool children.

The ``celery_app`` docstring promises that every failed task ends in
``circuif.dead_letter``; these are the two paths Celery handles specially and
only a prefork pool can produce (the embedded test worker uses threads, which
enforce no time limits and never lose a child process). A worker subprocess
runs the production app with 1 s / 2 s soft/hard limits and the misbehaving
tasks of ``tests/integration/workers/prefork_tasks.py`` (the dying task keeps
longer limits of its own, see there).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
import redis
from celery.exceptions import TimeLimitExceeded, WorkerLostError
from celery.result import AsyncResult
from kombu import Connection

from app.core.config import Settings
from app.workers.celery_app import DEFAULT_QUEUE, celery_app
from tests.integration.workers.helpers import (
    EXIT_TASK_NAME,
    HANG_TASK_NAME,
    PREFORK_TASKS_MODULE,
    WorkerProcess,
    run_worker,
    take_dead_letter,
)

pytestmark = pytest.mark.slow

_SOFT_TIME_LIMIT_SECONDS = 1
_TIME_LIMIT_SECONDS = 2
# Covers the hard limit, a pool child restart and the retry round trip, as
# well as two lost-child detections by the pool's 5 s periodic maintenance.
_OUTCOME_TIMEOUT_SECONDS = 30


@pytest.fixture(scope="module")
def prefork_worker(
    test_broker_url: str, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[WorkerProcess]:
    assert HANG_TASK_NAME not in celery_app.tasks, f"{PREFORK_TASKS_MODULE} imported by pytest"
    assert EXIT_TASK_NAME not in celery_app.tasks, f"{PREFORK_TASKS_MODULE} imported by pytest"
    # Stale probe tasks of an aborted earlier run would delay these ones.
    with Connection(test_broker_url) as connection, connection.channel() as channel:
        queue = celery_app.amqp.queues[DEFAULT_QUEUE](channel)
        queue.declare()
        queue.purge()
    with run_worker(
        celery_app,
        tmp_path_factory.mktemp("prefork-worker"),
        env={
            "CIRCUIF_BROKER__URL": test_broker_url,
            "CIRCUIF_BROKER__TASK_SOFT_TIME_LIMIT_SECONDS": str(_SOFT_TIME_LIMIT_SECONDS),
            "CIRCUIF_BROKER__TASK_TIME_LIMIT_SECONDS": str(_TIME_LIMIT_SECONDS),
        },
        include=[PREFORK_TASKS_MODULE],
    ) as worker:
        yield worker


@pytest.fixture
def execution_counter(redis_sync: redis.Redis, settings: Settings) -> Iterator[str]:
    """A Redis key the probe tasks increment on every execution."""
    key = f"{settings.redis.key_prefix}:tests:executions:{uuid.uuid4().hex}"
    try:
        yield key
    finally:
        redis_sync.delete(key)


def _executions(client: redis.Redis, key: str) -> int:
    return int(client.get(key) or 0)


def _assert_dead_lettered(
    broker_connection: Connection, result: AsyncResult, worker: WorkerProcess
) -> dict[str, object]:
    headers = take_dead_letter(broker_connection, result.id, _OUTCOME_TIMEOUT_SECONDS)
    assert headers is not None, f"the task was not dead-lettered; worker log:\n{worker.log()}"
    (death,) = headers["x-death"]
    assert death["queue"] == DEFAULT_QUEUE
    assert death["reason"] == "rejected"
    assert death["count"] == 1
    return headers


def test_task_killed_by_the_hard_time_limit_is_dead_lettered(
    prefork_worker: WorkerProcess,
    broker_connection: Connection,
    redis_sync: redis.Redis,
    execution_counter: str,
) -> None:
    result = celery_app.send_task(HANG_TASK_NAME, args=[execution_counter])
    try:
        _assert_dead_lettered(broker_connection, result, prefork_worker)

        assert _executions(redis_sync, execution_counter) == 1, "never re-run"
        # The failure is still recorded for tasks that keep results.
        assert result.state == "FAILURE"
        assert isinstance(result.result, TimeLimitExceeded)
        assert prefork_worker.is_running()
    finally:
        result.forget()


def test_task_whose_pool_child_dies_is_retried_once_then_dead_lettered(
    prefork_worker: WorkerProcess,
    broker_connection: Connection,
    redis_sync: redis.Redis,
    execution_counter: str,
) -> None:
    # The task has max_retries=1 and default_retry_delay=0.
    result = celery_app.send_task(EXIT_TASK_NAME, args=[execution_counter])
    try:
        headers = _assert_dead_lettered(broker_connection, result, prefork_worker)

        assert headers["retries"] == 1
        assert _executions(redis_sync, execution_counter) == 2
        assert result.state == "FAILURE"
        assert isinstance(result.result, WorkerLostError)
        assert prefork_worker.is_running()
    finally:
        result.forget()
