"""The dedicated heartbeat queue against the real RabbitMQ.

Heartbeats must never reach ``circuif.dead_letter`` (expired, displaced or
failed alike), at most one may wait in the queue, every worker consumes it,
and a change of the beat interval (the queue's ``x-message-ttl``) must not
stop workers from starting.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import redis
from amqp.exceptions import PreconditionFailed
from kombu import Connection, Producer, Queue

from app.workers.celery_app import (
    HEARTBEAT_QUEUE_NAME,
    TASK_EXCHANGE,
    celery_app,
    declare_replacing_on_mismatch,
    heartbeat_queue,
)
from app.workers.heartbeat import heartbeat, parse_heartbeats
from tests.integration.workers.helpers import contains_dead_letter, run_worker

_WAIT_SECONDS = 20


def _depth(connection: Connection, queue: Queue) -> int:
    with connection.channel() as channel:
        declared = queue(channel).queue_declare(passive=True)
    return int(declared.message_count)


def _purge(connection: Connection, queue: Queue) -> None:
    with connection.channel() as channel:
        bound = queue(channel)
        bound.declare()
        bound.purge()


@pytest.fixture
def scratch_queue_name(broker_connection: Connection) -> Iterator[str]:
    name = f"circuif-test-{uuid.uuid4().hex[:12]}"
    yield name
    with broker_connection.channel() as channel:
        Queue(name, channel=channel).delete()


def test_only_the_newest_heartbeat_waits_and_a_rejected_one_is_dropped(
    broker_connection: Connection,
) -> None:
    queue = celery_app.amqp.queues[HEARTBEAT_QUEUE_NAME]
    _purge(broker_connection, queue)

    sent = [heartbeat.apply_async().id for _ in range(3)]

    assert _depth(broker_connection, queue) == 1
    with broker_connection.channel() as channel:
        message = queue(channel).get(no_ack=False)
        assert message is not None
        assert message.headers["id"] == sent[-1]  # drop-head keeps the newest
        # What a worker does with a heartbeat that raised (e.g. Redis down).
        message.reject(requeue=False)
    assert _depth(broker_connection, queue) == 0
    assert not any(contains_dead_letter(broker_connection, task_id) for task_id in sent)


def test_expired_heartbeats_are_dropped_not_dead_lettered(
    broker_connection: Connection, scratch_queue_name: str
) -> None:
    # The heartbeat queue's arguments with a 200 ms interval, on a scratch
    # queue: the real queue's TTL is the full beat interval.
    queue = Queue(
        scratch_queue_name,
        routing_key=scratch_queue_name,
        durable=True,
        queue_arguments=heartbeat_queue(0.2).queue_arguments,
    )
    task_id = str(uuid.uuid4())
    with broker_connection.channel() as channel:
        queue(channel).declare()
        Producer(channel).publish(
            {}, routing_key=scratch_queue_name, headers={"id": task_id}, delivery_mode=2
        )

    deadline = time.monotonic() + _WAIT_SECONDS
    while _depth(broker_connection, queue) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert _depth(broker_connection, queue) == 0, "the heartbeat did not expire"
    assert not contains_dead_letter(broker_connection, task_id)


def test_declare_replacing_on_mismatch(
    broker_connection: Connection, scratch_queue_name: str
) -> None:
    def queue(ttl_ms: int) -> Queue:
        return Queue(
            scratch_queue_name,
            TASK_EXCHANGE,
            routing_key=scratch_queue_name,
            durable=True,
            queue_arguments={"x-message-ttl": ttl_ms, "x-max-length": 1},
        )

    assert declare_replacing_on_mismatch(broker_connection, queue(1000)) is False
    assert declare_replacing_on_mismatch(broker_connection, queue(1000)) is False
    assert declare_replacing_on_mismatch(broker_connection, queue(2000)) is True
    with broker_connection.channel() as channel:
        queue(2000)(channel).declare()  # now matches: no PRECONDITION_FAILED


@pytest.mark.slow
def test_worker_replaces_a_heartbeat_queue_of_another_interval_and_consumes_it(
    broker_connection: Connection,
    redis_sync: redis.Redis,
    heartbeat_hash: str,
    tmp_path: Path,
) -> None:
    current = celery_app.amqp.queues[HEARTBEAT_QUEUE_NAME]
    # The queue as a deployment with another beat interval declared it.
    previous = heartbeat_queue(12.345)
    with broker_connection.channel() as channel:
        current(channel).delete()
        previous(channel).declare()
    with broker_connection.channel() as channel, pytest.raises(PreconditionFailed):
        current(channel).queue_declare()

    started = datetime.now(UTC)
    # Started like a dedicated verification worker: -Q does not list the
    # heartbeat queue, yet the worker has to consume it.
    with run_worker(celery_app, tmp_path, queues=["verification"]) as worker:
        heartbeat.delay()
        deadline = time.monotonic() + _WAIT_SECONDS
        while time.monotonic() < deadline:
            beats = parse_heartbeats(redis_sync.hgetall(heartbeat_hash))
            if any(beat >= started for beat in beats.values()):
                break
            time.sleep(0.1)
        else:
            pytest.fail(f"the worker did not record a heartbeat:\n{worker.log()}")
        assert "heartbeat_queue_replaced" in worker.log()

    with broker_connection.channel() as channel:
        current(channel).queue_declare()  # declared with the current arguments
