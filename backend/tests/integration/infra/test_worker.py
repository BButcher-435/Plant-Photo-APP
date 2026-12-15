"""Celery worker against the real RabbitMQ: heartbeat and dead-lettering.

The embedded worker runs on the test vhost only (``test_broker_url``), so it
never competes with a development worker for messages. The prefork-only
failure paths (hard time limit, lost pool child) are covered by
``tests/integration/workers/test_prefork_reliability.py``.
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import redis
from celery.contrib.testing.worker import start_worker
from kombu import Connection

from app.core.config import Settings
from app.workers.celery_app import celery_app
from app.workers.heartbeat import HEARTBEAT_STALE_FACTOR, heartbeat, parse_heartbeats
from tests.integration.workers.helpers import take_dead_letter

pytestmark = pytest.mark.integration

_WAIT_SECONDS = 20


@celery_app.task(name="circuif.maintenance.fail_for_dead_letter_test")
def _always_fails() -> None:
    msg = "expected failure"
    raise RuntimeError(msg)


@pytest.fixture(scope="module")
def worker(test_broker_url: str) -> Iterator[Any]:
    # The "threads" pool: with the embedded "solo" pool, acks/rejects are only
    # flushed on the next event-loop wake-up (up to ~10 s later).
    with start_worker(
        celery_app,
        pool="threads",
        concurrency=1,
        perform_ping_check=False,
        shutdown_timeout=30,
        loglevel="WARNING",
    ) as embedded:
        yield embedded
        # Stopping by flag alone waits for the event loop's next timer (up to
        # 10 s); a remote shutdown command wakes it at once.
        celery_app.control.shutdown(destination=[embedded.hostname])


def test_heartbeat_task_records_worker_and_prunes_stale_entries(
    settings: Settings, heartbeat_hash: tuple[redis.Redis, str]
) -> None:
    client, key = heartbeat_hash
    interval = settings.broker.heartbeat_interval_seconds
    now = datetime.now(UTC)
    client.hset(
        key,
        mapping={
            "celery@alive": (now - timedelta(seconds=interval)).isoformat(),
            "celery@dead": (now - timedelta(seconds=interval * 10)).isoformat(),
            "celery@garbage": "not-a-timestamp",
        },
    )

    heartbeat.apply()

    raw = client.hgetall(key)
    beats = parse_heartbeats(raw)
    assert set(beats) - {"celery@alive"}, "the executing host must be recorded"
    assert "celery@alive" in beats
    assert "celery@dead" not in beats
    assert b"celery@garbage" not in raw
    assert now - timedelta(seconds=1) <= max(beats.values()) <= datetime.now(UTC)
    assert 0 < client.ttl(key) <= math.ceil(interval * HEARTBEAT_STALE_FACTOR)


@pytest.mark.usefixtures("worker")
def test_heartbeat_end_to_end_through_rabbitmq(heartbeat_hash: tuple[redis.Redis, str]) -> None:
    client, key = heartbeat_hash
    started = datetime.now(UTC)

    heartbeat.delay()

    deadline = time.monotonic() + _WAIT_SECONDS
    while time.monotonic() < deadline:
        if any(beat >= started for beat in parse_heartbeats(client.hgetall(key)).values()):
            return
        time.sleep(0.1)
    pytest.fail("the worker did not record a heartbeat")


@pytest.mark.usefixtures("worker")
def test_failed_task_is_dead_lettered(test_broker_url: str) -> None:
    result = _always_fails.delay()

    with Connection(test_broker_url) as connection:
        found = take_dead_letter(connection, result.id, _WAIT_SECONDS)

    result.forget()
    assert found is not None, "the failed task was not dead-lettered"
    (death,) = found["x-death"]
    assert death["queue"] == "maintenance"
    assert death["reason"] == "rejected"
