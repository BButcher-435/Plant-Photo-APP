"""Celery configuration: reliability flags, queues, dead-lettering and routing."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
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
from app.workers import celery_app as celery_app_module
from app.workers.badge import award_badges
from app.workers.base import CircuifTask, DeadLetterOnTimeoutRequest
from app.workers.celery_app import (
    BADGES_TASK_NAME,
    CLEANUP_TASK_NAME,
    CONTEST_LIFECYCLE_TASK_NAME,
    CONTESTS_TASK_NAME,
    DEAD_LETTER_QUEUE,
    FEED_TASK_NAME,
    HEARTBEAT_QUEUE_NAME,
    HEARTBEAT_TASK_NAME,
    MAP_TASK_NAME,
    MEDIA_GC_TASK_NAME,
    OUTBOX_CLEANUP_SCHEDULE,
    OUTBOX_RELAY_QUEUE_NAME,
    RELAY_TASK_NAME,
    TASK_MODULES,
    TASK_QUEUE_NAMES,
    WORKER_QUEUE_NAMES,
    ConsumeHeartbeatQueue,
    DeclareDeadLetterTopology,
    DeclareOutboxRelayQueue,
    celery_app,
    create_celery_app,
    heartbeat_queue,
    mock_verification_adapters,
    outbox_relay_queue,
    warn_about_mock_adapters,
)
from app.workers.contests import contest_lifecycle, record_contest_entries
from app.workers.fanout import fanout_feed
from app.workers.heartbeat import heartbeat
from app.workers.heatmap import update_heatmap
from app.workers.maintenance import media_gc
from app.workers.outbox import cleanup_outbox, relay
from tests.logs import capture_module_logs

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

    assert set(queues) == {*_TASK_QUEUES, "outbox_relay", "heartbeat"}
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
        "default,verification,fanout,badges,outbox,maintenance,outbox_relay,heartbeat"
    )
    assert {queue.name for queue in app.conf.task_queues} == set(WORKER_QUEUE_NAMES)
    # Only real work is dead-lettered; the relay and heartbeat queues are not.
    assert OUTBOX_RELAY_QUEUE_NAME not in TASK_QUEUE_NAMES
    assert HEARTBEAT_QUEUE_NAME not in TASK_QUEUE_NAMES


def test_outbox_relay_queue_keeps_one_message_and_is_never_dead_lettered(app: Celery) -> None:
    queue = app.amqp.queues[OUTBOX_RELAY_QUEUE_NAME]

    assert queue.name == "outbox_relay"
    assert queue.durable is True
    assert queue.routing_key == "outbox_relay"
    assert queue.exchange.name == "circuif"
    # No dead-letter exchange and no TTL: a waiting relay request is only
    # ever displaced by a newer one.
    assert queue.queue_arguments == {"x-max-length": 1, "x-overflow": "drop-head"}
    assert outbox_relay_queue().queue_arguments == queue.queue_arguments


def test_outbox_relay_queue_is_reconciled_by_a_worker_bootstep(app: Celery) -> None:
    assert DeclareOutboxRelayQueue in app.steps["worker"]


@pytest.mark.parametrize(
    ("select", "exclude", "consumed"),
    [
        ((), (), set(WORKER_QUEUE_NAMES)),
        (("verification",), (), {"verification", "outbox_relay", "heartbeat"}),
        # The -Q list compose and the README used before the relay queue existed.
        (
            ("default", "verification", "fanout", "badges", "outbox", "maintenance", "heartbeat"),
            (),
            set(WORKER_QUEUE_NAMES),
        ),
        ((), ("outbox_relay", "fanout"), set(WORKER_QUEUE_NAMES) - {"fanout"}),
    ],
)
def test_every_worker_consumes_the_outbox_relay_queue(
    settings: Settings, select: tuple[str, ...], exclude: tuple[str, ...], consumed: set[str]
) -> None:
    app = create_celery_app(settings)
    try:
        # What the worker does with -Q/-X before its bootsteps are created.
        app.amqp.queues.select(list(select))
        app.amqp.queues.deselect(list(exclude))

        ConsumeHeartbeatQueue(SimpleNamespace(app=app))
        DeclareOutboxRelayQueue(SimpleNamespace(app=app))

        assert set(app.amqp.queues.consume_from) == consumed
    finally:
        celery_app.set_current()


def test_the_compose_worker_consumes_every_worker_queue() -> None:
    compose = Path(__file__).resolve().parents[3] / "docker-compose.yml"
    if not compose.is_file():
        pytest.skip("docker-compose.yml is not part of this checkout (container run)")
    lines = [line.strip() for line in compose.read_text(encoding="utf-8").splitlines()]
    queue_lists = [lines[index + 1] for index, line in enumerate(lines) if line == "- -Q"]

    assert queue_lists == [f"- {','.join(WORKER_QUEUE_NAMES)}"]


# A ``-Q`` option followed by a comma-separated queue list, in prose or in a
# shell snippet.
_DOCUMENTED_QUEUE_LIST = re.compile(r"(?<![\w-])-Q\s+([a-z_]+(?:,[a-z_]+)+)")


@pytest.mark.parametrize("document", ["README.md", "docs/architecture.md"])
def test_documented_worker_commands_consume_every_worker_queue(document: str) -> None:
    path = Path(__file__).resolve().parents[3] / document
    if not path.is_file():
        pytest.skip(f"{document} is not part of this checkout (container run)")

    queue_lists = _DOCUMENTED_QUEUE_LIST.findall(path.read_text(encoding="utf-8"))

    assert queue_lists, f"{document} documents no worker -Q list"
    assert set(queue_lists) == {",".join(WORKER_QUEUE_NAMES)}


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
        ("circuif.outbox.relay", "outbox_relay"),
        ("circuif.outbox.cleanup", "maintenance"),
        ("circuif.verification.reconcile", "maintenance"),
        ("circuif.outbox.something_else", "outbox"),
        ("circuif.maintenance.purge_expired_uploads", "maintenance"),
        (HEARTBEAT_TASK_NAME, "heartbeat"),
        ("circuif.default.agenda", "default"),
        ("circuif.default.notifications", "default"),
        ("circuif.maintenance.notifications_purge", "maintenance"),
        ("circuif.default.map", "default"),
        ("circuif.badges.award", "badges"),
        ("circuif.fanout.feed", "fanout"),
        ("circuif.default.contests", "default"),
        ("circuif.maintenance.contest_lifecycle", "maintenance"),
        ("circuif.maintenance.media_gc", "maintenance"),
        ("circuif.default.account_erasure", "default"),
        ("circuif.default.observation_privacy", "default"),
        ("circuif.maintenance.account_erasure_sweep", "maintenance"),
        ("circuif.unknown.task", "default"),
        ("celery.chord_unlock", "default"),
    ],
)
def test_tasks_are_routed_by_name_prefix(app: Celery, task_name: str, queue: str) -> None:
    route = app.amqp.router.route({}, task_name, (), {})

    assert route["queue"].name == queue


def test_beat_schedules_heartbeat_relay_and_cleanup(app: Celery, settings: Settings) -> None:
    schedule = app.conf.beat_schedule

    assert list(schedule) == [
        "worker-heartbeat",
        "outbox-relay",
        "outbox-cleanup",
        "refresh-token-purge",
        "verification-reconcile",
        "notifications-purge",
        "contest-lifecycle",
        "media-gc",
        "account-erasure-sweep",
    ]
    entry = schedule["worker-heartbeat"]
    assert entry["task"] == HEARTBEAT_TASK_NAME
    assert entry["schedule"] == settings.broker.heartbeat_interval_seconds
    relay_entry = schedule["outbox-relay"]
    assert relay_entry["task"] == RELAY_TASK_NAME
    assert relay_entry["schedule"] == settings.outbox.relay_interval_seconds
    cleanup_entry = schedule["outbox-cleanup"]
    assert cleanup_entry["task"] == CLEANUP_TASK_NAME
    assert cleanup_entry["schedule"] == OUTBOX_CLEANUP_SCHEDULE
    assert OUTBOX_CLEANUP_SCHEDULE.remaining_estimate(OUTBOX_CLEANUP_SCHEDULE.now()).days == 0
    # No per-message expiry anywhere: an AMQP ``expiration`` on a
    # dead-lettered queue used to send every expired heartbeat to
    # circuif.dead_letter, and a relay request must never expire unrun.
    for periodic in schedule.values():
        assert "options" not in periodic


def test_relay_interval_follows_the_settings(settings: Settings) -> None:
    outbox = settings.outbox.model_copy(update={"relay_interval_seconds": 7.5})
    app = create_celery_app(settings.model_copy(update={"outbox": outbox}))
    try:
        assert app.conf.beat_schedule["outbox-relay"]["schedule"] == 7.5
    finally:
        celery_app.set_current()


def test_outbox_tasks_are_registered() -> None:
    assert "app.workers.outbox" in celery_app.conf.include
    relay_task = celery_app.tasks[RELAY_TASK_NAME]
    cleanup_task = celery_app.tasks[CLEANUP_TASK_NAME]
    assert relay_task.name == relay.name
    assert cleanup_task.name == cleanup_outbox.name == cleanup_outbox.task.name
    for task in (relay_task, cleanup_task):
        assert isinstance(task, CircuifTask)
        assert task.ignore_result is True
        assert task.acks_late is True


def test_heatmap_consumer_task_is_registered_on_the_default_queue(
    app: Celery, settings: Settings
) -> None:
    assert "app.workers.heatmap" in TASK_MODULES
    assert "app.workers.heatmap" in celery_app.conf.include
    task = celery_app.tasks[MAP_TASK_NAME]
    assert task.name == update_heatmap.name == "circuif.default.map"
    assert isinstance(task, CircuifTask)
    assert task.ignore_result is True
    assert task.acks_late is True
    assert task.max_retries == settings.outbox.max_attempts
    assert app.amqp.router.route({}, MAP_TASK_NAME, (), {})["queue"].name == "default"


def test_badge_consumer_task_is_registered_on_the_badges_queue(
    app: Celery, settings: Settings
) -> None:
    assert "app.workers.badge" in TASK_MODULES
    assert "app.workers.badge" in celery_app.conf.include
    task = celery_app.tasks[BADGES_TASK_NAME]
    assert task.name == award_badges.name == "circuif.badges.award"
    assert isinstance(task, CircuifTask)
    assert task.ignore_result is True
    assert task.acks_late is True
    assert task.max_retries == settings.outbox.max_attempts
    assert app.amqp.router.route({}, BADGES_TASK_NAME, (), {})["queue"].name == "badges"


def test_feed_consumer_task_is_registered_on_the_fanout_queue(
    app: Celery, settings: Settings
) -> None:
    assert "app.workers.fanout" in TASK_MODULES
    assert "app.workers.fanout" in celery_app.conf.include
    task = celery_app.tasks[FEED_TASK_NAME]
    assert task.name == fanout_feed.name == "circuif.fanout.feed"
    assert isinstance(task, CircuifTask)
    assert task.ignore_result is True
    assert task.acks_late is True
    assert task.max_retries == settings.outbox.max_attempts
    assert app.amqp.router.route({}, FEED_TASK_NAME, (), {})["queue"].name == "fanout"


def test_contest_consumer_task_is_registered_on_the_default_queue(
    app: Celery, settings: Settings
) -> None:
    assert "app.workers.contests" in TASK_MODULES
    assert "app.workers.contests" in celery_app.conf.include
    task = celery_app.tasks[CONTESTS_TASK_NAME]
    assert task.name == record_contest_entries.name == "circuif.default.contests"
    assert isinstance(task, CircuifTask)
    assert task.ignore_result is True
    assert task.acks_late is True
    assert task.max_retries == settings.outbox.max_attempts
    assert app.amqp.router.route({}, CONTESTS_TASK_NAME, (), {})["queue"].name == "default"


def test_contest_lifecycle_is_a_maintenance_beat_task(app: Celery, settings: Settings) -> None:
    task = celery_app.tasks[CONTEST_LIFECYCLE_TASK_NAME]
    assert task.name == contest_lifecycle.name == "circuif.maintenance.contest_lifecycle"
    assert isinstance(task, CircuifTask)
    assert task.ignore_result is True
    # An exact route, like the other maintenance tasks.
    assert app.conf.task_routes[CONTEST_LIFECYCLE_TASK_NAME] == {"queue": "maintenance"}
    entry = app.conf.beat_schedule["contest-lifecycle"]
    assert entry["task"] == CONTEST_LIFECYCLE_TASK_NAME
    assert entry["schedule"] == settings.contests.lifecycle_interval_seconds


def test_contest_lifecycle_interval_follows_the_settings(settings: Settings) -> None:
    contests = settings.contests.model_copy(update={"lifecycle_interval_seconds": 12.5})
    app = create_celery_app(settings.model_copy(update={"contests": contests}))
    try:
        assert app.conf.beat_schedule["contest-lifecycle"]["schedule"] == 12.5
    finally:
        celery_app.set_current()


def test_media_gc_is_a_maintenance_beat_task(app: Celery, settings: Settings) -> None:
    task = celery_app.tasks[MEDIA_GC_TASK_NAME]
    assert task.name == media_gc.name == "circuif.maintenance.media_gc"
    assert isinstance(task, CircuifTask)
    assert task.ignore_result is True
    assert app.conf.task_routes[MEDIA_GC_TASK_NAME] == {"queue": "maintenance"}
    entry = app.conf.beat_schedule["media-gc"]
    assert entry["task"] == MEDIA_GC_TASK_NAME
    assert entry["schedule"] == settings.media.gc_interval_seconds


def test_media_gc_interval_follows_the_settings(settings: Settings) -> None:
    media = settings.media.model_copy(update={"gc_interval_seconds": 900})
    app = create_celery_app(settings.model_copy(update={"media": media}))
    try:
        assert app.conf.beat_schedule["media-gc"]["schedule"] == 900
    finally:
        celery_app.set_current()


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


def _deployed(environment: str, **verification: str) -> Settings:
    secret = "x7Rq2vLp9sKd4mWz8nTb3cHy6fGj1aE5"
    return Settings.model_validate(
        {
            "environment": environment,
            "public_base_url": "https://api.circuif.example",
            "security": {"jwt_secret": secret, "refresh_token_pepper": secret[::-1]},
            "storage": {
                "secret_key": "a-production-storage-secret",
                "presign_endpoint_url": "https://s3.circuif.example",
            },
            "verification": verification,
        }
    )


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_workers_warn_about_mock_verification_adapters_when_deployed(environment: str) -> None:
    settings = _deployed(environment)

    with capture_module_logs(celery_app_module) as logs:
        names = warn_about_mock_adapters(settings)

    assert names == ["verification.classifier", "verification.external_reference"]
    assert [(log["event"], log["setting"], log["log_level"]) for log in logs] == [
        ("verification_mock_adapter_in_use", "verification.classifier", "warning"),
        ("verification_mock_adapter_in_use", "verification.external_reference", "warning"),
    ]
    assert all(log["environment"] == environment for log in logs)


def test_real_adapters_and_development_raise_no_warning(settings: Settings) -> None:
    real = _deployed("production", classifier="acme.models:Classifier", external_reference="gbif")

    with capture_module_logs(celery_app_module) as logs:
        assert warn_about_mock_adapters(real) == []
        # Development and test use the mocks on purpose.
        assert warn_about_mock_adapters(settings) == []

    assert logs == []
    assert mock_verification_adapters(settings) == [
        "verification.classifier",
        "verification.external_reference",
    ]
