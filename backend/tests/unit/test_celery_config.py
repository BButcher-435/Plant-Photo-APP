"""Celery configuration: reliability flags, queues, dead-lettering and routing."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from billiard.einfo import ExceptionInfo
from celery import Celery
from celery.contrib.testing.mocks import TaskMessage
from celery.exceptions import TimeLimitExceeded
from celery.utils.imports import symbol_by_name
from celery.worker.request import Request

from app.core.config import BrokerSettings, Settings
from app.workers.base import CircuifTask, DeadLetterOnTimeoutRequest
from app.workers.celery_app import (
    DEAD_LETTER_QUEUE,
    HEARTBEAT_QUEUE_NAME,
    HEARTBEAT_TASK_NAME,
    WORKER_QUEUE_NAMES,
    ConsumeHeartbeatQueue,
    DeclareDeadLetterTopology,
    celery_app,
    create_celery_app,
    heartbeat_queue,
)
from app.workers.heartbeat import heartbeat

_TASK_QUEUES = {"default", "verification", "fanout", "badges", "outbox", "maintenance"}


@pytest.fixture(scope="module")
def app(settings: Settings) -> Iterator[Celery]:
    yield create_celery_app(settings)
    # A new Celery instance makes itself the current app; restore the real one.
    celery_app.set_current()


def test_broker_and_backend_come_from_settings(app: Celery, settings: Settings) -> None:
    assert app.main == "circuif"
    assert app.conf.broker_url == settings.broker.url
    assert app.conf.result_backend == settings.broker.result_backend
    assert app.conf.result_expires == settings.broker.result_expires_seconds


def test_module_app_uses_process_settings(settings: Settings) -> None:
    assert celery_app.conf.broker_url == settings.broker.url


def test_serialization_is_json_only(app: Celery) -> None:
    assert app.conf.task_serializer == "json"
    assert app.conf.result_serializer == "json"
    assert app.conf.accept_content == ["json"]
    assert app.conf.result_accept_content == ["json"]
    assert str(app.conf.timezone) == "UTC"
    assert app.conf.enable_utc is True


def test_delivery_guarantees(app: Celery) -> None:
    assert app.conf.task_acks_late is True
    assert app.conf.task_acks_on_failure is False
    assert app.conf.task_acks_on_timeout is True
    assert app.conf.task_reject_on_worker_lost is True
    assert app.conf.task_retry_on_worker_lost is True
    assert app.conf.worker_prefetch_multiplier == 1
    assert app.conf.task_default_delivery_mode == "persistent"
    assert app.conf.broker_transport_options == {"confirm_publish": True}
    assert app.conf.broker_connection_retry_on_startup is True
    assert app.conf.worker_cancel_long_running_tasks_on_connection_loss is True


def test_time_limits_come_from_settings(app: Celery, settings: Settings) -> None:
    assert app.conf.task_soft_time_limit == settings.broker.task_soft_time_limit_seconds
    assert app.conf.task_time_limit == settings.broker.task_time_limit_seconds


def test_logging_is_left_to_the_application(app: Celery) -> None:
    assert app.conf.worker_hijack_root_logger is False


def test_task_queues_are_durable_and_dead_lettered(app: Celery) -> None:
    queues = {queue.name: queue for queue in app.conf.task_queues}

    assert set(queues) == {*_TASK_QUEUES, "heartbeat"}
    for name in _TASK_QUEUES:
        queue = queues[name]
        assert queue.durable is True
        assert queue.routing_key == name
        assert queue.exchange.name == "circuif"
        assert queue.exchange.type == "direct"
        assert queue.queue_arguments == {"x-dead-letter-exchange": "circuif.dlx"}


def test_worker_queue_list_covers_every_declared_queue(app: Celery) -> None:
    # The compose/README ``-Q`` list is this tuple, in this order.
    assert ",".join(WORKER_QUEUE_NAMES) == (
        "default,verification,fanout,badges,outbox,maintenance,heartbeat"
    )
    assert {queue.name for queue in app.conf.task_queues} == set(WORKER_QUEUE_NAMES)


def test_heartbeat_queue_keeps_one_fresh_message_and_is_never_dead_lettered(
    app: Celery, settings: Settings
) -> None:
    queue = app.amqp.queues[HEARTBEAT_QUEUE_NAME]

    assert queue.name == "heartbeat"
    assert queue.durable is True
    assert queue.routing_key == "heartbeat"
    assert queue.exchange.name == "circuif"
    assert queue.queue_arguments == {
        "x-message-ttl": round(settings.broker.heartbeat_interval_seconds * 1000),
        "x-max-length": 1,
        "x-overflow": "drop-head",
    }


@pytest.mark.parametrize(
    ("interval", "ttl_ms"), [(30.0, 30_000), (2.5, 2_500), (0.0004, 1), (0.0015, 2)]
)
def test_heartbeat_queue_ttl_is_the_interval_in_whole_milliseconds(
    interval: float, ttl_ms: int
) -> None:
    assert heartbeat_queue(interval).queue_arguments["x-message-ttl"] == ttl_ms


def test_heartbeat_queue_ttl_follows_the_settings(settings: Settings) -> None:
    broker = BrokerSettings.model_validate(
        {**settings.broker.model_dump(), "heartbeat_interval_seconds": 5}
    )
    app = create_celery_app(settings.model_copy(update={"broker": broker}))
    try:
        queue = app.amqp.queues[HEARTBEAT_QUEUE_NAME]
        assert queue.queue_arguments["x-message-ttl"] == 5_000
        assert app.conf.beat_schedule["worker-heartbeat"]["schedule"] == 5
    finally:
        celery_app.set_current()


def test_dead_letter_queue_is_never_consumed_as_a_task_queue(app: Celery) -> None:
    assert DEAD_LETTER_QUEUE.name == "circuif.dead_letter"
    assert DEAD_LETTER_QUEUE.durable is True
    assert DEAD_LETTER_QUEUE.exchange.name == "circuif.dlx"
    assert DEAD_LETTER_QUEUE.exchange.type == "fanout"
    assert DEAD_LETTER_QUEUE.exchange.durable is True
    assert DEAD_LETTER_QUEUE.name not in app.amqp.queues


def test_dead_letter_topology_is_declared_by_a_consumer_bootstep(app: Celery) -> None:
    assert DeclareDeadLetterTopology in app.steps["consumer"]


def test_heartbeat_queue_is_handled_by_a_worker_bootstep(app: Celery) -> None:
    # Worker steps start before the consumer, so the heartbeat queue is
    # reconciled before the consumer declares it.
    assert ConsumeHeartbeatQueue in app.steps["worker"]


@pytest.mark.parametrize(
    ("select", "exclude", "consumed"),
    [
        ((), (), set(WORKER_QUEUE_NAMES)),
        (("verification",), (), {"verification", "heartbeat"}),
        (("default", "heartbeat"), (), {"default", "heartbeat"}),
        ((), ("heartbeat", "fanout"), set(WORKER_QUEUE_NAMES) - {"fanout"}),
    ],
)
def test_every_worker_consumes_the_heartbeat_queue(
    settings: Settings, select: tuple[str, ...], exclude: tuple[str, ...], consumed: set[str]
) -> None:
    app = create_celery_app(settings)
    try:
        # What the worker does with -Q/-X before its bootsteps are created.
        app.amqp.queues.select(list(select))
        app.amqp.queues.deselect(list(exclude))

        ConsumeHeartbeatQueue(SimpleNamespace(app=app))

        assert set(app.amqp.queues.consume_from) == consumed
    finally:
        celery_app.set_current()


@pytest.mark.parametrize(
    ("task_name", "queue"),
    [
        ("circuif.verification.verify_observation", "verification"),
        ("circuif.fanout.push_to_followers", "fanout"),
        ("circuif.badges.evaluate", "badges"),
        ("circuif.outbox.relay", "outbox"),
        ("circuif.maintenance.purge_expired_uploads", "maintenance"),
        (HEARTBEAT_TASK_NAME, "heartbeat"),
        ("circuif.unknown.task", "default"),
        ("celery.chord_unlock", "default"),
    ],
)
def test_tasks_are_routed_by_name_prefix(app: Celery, task_name: str, queue: str) -> None:
    route = app.amqp.router.route({}, task_name, (), {})

    assert route["queue"].name == queue


def test_beat_only_schedules_the_heartbeat(app: Celery, settings: Settings) -> None:
    schedule = app.conf.beat_schedule

    assert list(schedule) == ["worker-heartbeat"]
    entry = schedule["worker-heartbeat"]
    assert entry["task"] == HEARTBEAT_TASK_NAME
    assert entry["schedule"] == settings.broker.heartbeat_interval_seconds
    # No per-message expiry: an AMQP ``expiration`` on a dead-lettered queue
    # used to send every expired heartbeat to circuif.dead_letter.
    assert "options" not in entry


def test_heartbeat_task_is_registered_with_the_delivery_policy() -> None:
    assert "app.workers.heartbeat" in celery_app.conf.include
    task = celery_app.tasks[HEARTBEAT_TASK_NAME]
    assert task.name == heartbeat.name == "circuif.heartbeat.record"
    assert task.ignore_result is True
    assert task.acks_late is True
    assert task.acks_on_failure is False
    assert task.acks_on_timeout is True
    assert task.reject_on_worker_lost is True


def test_every_task_dead_letters_hard_time_limit_kills(app: Celery) -> None:
    assert app.task_cls is CircuifTask
    assert issubclass(app.Task, CircuifTask)
    for task in (celery_app.tasks[HEARTBEAT_TASK_NAME], app.tasks["celery.chord_unlock"]):
        assert isinstance(task, CircuifTask)
        assert symbol_by_name(task.Request) is DeadLetterOnTimeoutRequest


# --- DeadLetterOnTimeoutRequest -------------------------------------------
# The behaviour against a real broker and prefork pool is covered by
# tests/integration/workers/test_prefork_reliability.py; these pin the contract
# of the request class itself, with the hooks the worker would call.

_PROBE_TASK = "circuif.tests.request_probe"


@pytest.fixture(scope="module")
def memory_app(settings: Settings) -> Iterator[Celery]:
    broker = BrokerSettings.model_validate(
        {**settings.broker.model_dump(), "result_backend": "cache+memory://"}
    )
    app = create_celery_app(settings.model_copy(update={"broker": broker}))

    # Not shared: it must not be registered on Celery apps created later.
    @app.task(name=_PROBE_TASK, shared=False)
    def _probe() -> None: ...

    yield app
    celery_app.set_current()


def _request(app: Celery, request_cls: type[Request]) -> tuple[Request, Mock, Mock]:
    on_ack, on_reject = Mock(name="on_ack"), Mock(name="on_reject")
    request = request_cls(TaskMessage(_PROBE_TASK), app=app, on_ack=on_ack, on_reject=on_reject)
    return request, on_ack, on_reject


def _failure(exc: BaseException) -> Any:
    # Built like billiard does for exceptions raised outside the task body:
    # the exception arrives wrapped in ExceptionWithTraceback.
    try:
        raise exc
    except BaseException:
        return ExceptionInfo()


def test_hard_time_limit_kill_is_rejected_without_requeue(memory_app: Celery) -> None:
    request, on_ack, on_reject = _request(memory_app, DeadLetterOnTimeoutRequest)

    # The prefork pool reports the kill to on_failure first, then on_timeout.
    request.on_failure(_failure(TimeLimitExceeded(2)))
    request.on_timeout(soft=False, timeout=2)

    on_reject.assert_called_once()
    assert on_reject.call_args.args[-1] is False  # requeue
    on_ack.assert_not_called()
    assert request.acknowledged is True
    result = memory_app.AsyncResult(request.id)
    assert result.state == "FAILURE"
    assert isinstance(result.result, TimeLimitExceeded)


def test_plain_celery_request_would_drop_the_killed_task(memory_app: Celery) -> None:
    # Why the subclass exists: with acks_on_timeout the stock request acks
    # (and RabbitMQ discards) a task killed by the hard time limit.
    request, on_ack, on_reject = _request(memory_app, Request)

    request.on_failure(_failure(TimeLimitExceeded(2)))

    on_ack.assert_called_once()
    on_reject.assert_not_called()


def test_other_failures_keep_the_stock_handling(memory_app: Celery) -> None:
    request, on_ack, on_reject = _request(memory_app, DeadLetterOnTimeoutRequest)

    request.on_failure(_failure(RuntimeError("boom")))

    on_reject.assert_called_once()
    assert on_reject.call_args.args[-1] is False
    on_ack.assert_not_called()


def test_soft_time_limit_alone_settles_nothing(memory_app: Celery) -> None:
    # The task body gets SoftTimeLimitExceeded and may still finish; only its
    # outcome (success, failure or the hard kill) settles the message.
    request, on_ack, on_reject = _request(memory_app, DeadLetterOnTimeoutRequest)

    request.on_timeout(soft=True, timeout=1)

    on_ack.assert_not_called()
    on_reject.assert_not_called()
    assert request.acknowledged is False
