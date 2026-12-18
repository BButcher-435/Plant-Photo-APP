"""Celery application: RabbitMQ broker, Redis result backend.

Start a worker with ``celery -A app.workers.celery_app worker`` and the
scheduler with ``celery -A app.workers.celery_app beat``.

Delivery guarantees: tasks are acknowledged only after they finish
(``acks_late``), messages are persistent and publishes are confirmed by the
broker, so a crashed worker or broker restart never silently loses work. Every
task therefore has to be idempotent (the transactional outbox and the
``processed_events`` table make domain event handlers so).

Every failed task of a task queue ends in the ``circuif.dead_letter`` queue,
through the ``circuif.dlx`` exchange, for inspection and manual replay:

* a task that raises (including ``SoftTimeLimitExceeded``) is rejected
  without requeue;
* a task killed by the hard time limit is rejected without requeue as well,
  by the request class of the project base task
  (:class:`app.workers.base.CircuifTask`, the default task class of this app).
  ``task_acks_on_timeout`` stays enabled only for a task declared with another
  base class: Celery then acknowledges (drops) the message rather than
  requeueing a task that would most likely hang again, forever;
* a task whose worker process dies (``WorkerLostError``) is retried after
  ``default_retry_delay`` at most ``max_retries`` times and then
  dead-lettered, so a poison message cannot loop.

The failure is also logged and, unless the task ignores its result, stored in
the result backend for ``result_expires`` seconds. The dead-letter queue is
declared by a consumer bootstep and is intentionally not a task queue, so
workers never consume (and re-execute) dead letters.

Tasks are routed by name: ``circuif.<queue>.<task>`` goes to ``<queue>``.
Exceptions are listed in :data:`TASK_ROUTES` by exact name: the outbox relay
(``circuif.outbox.relay``) has a queue of its own, see
:func:`outbox_relay_queue`, and the outbox cleanup, the verification
reconcile (``circuif.verification.reconcile``), the notifications purge
(``circuif.maintenance.notifications_purge``), the contest lifecycle
(``circuif.maintenance.contest_lifecycle``), the media garbage collection
(``circuif.maintenance.media_gc``) and the account erasure sweep
(``circuif.maintenance.account_erasure_sweep``) run on ``maintenance``. Tasks
named ``circuif.default.<task>`` (the journal, notification, heatmap,
contest, account erasure and location preference consumers) fall through to
the default queue; the badge consumer
(``circuif.badges.award``) goes to ``badges`` and the feed fan-out consumer
(``circuif.fanout.feed``) to ``fanout`` by their names.

The worker heartbeat (:mod:`app.workers.heartbeat`) and the outbox relay
have queues of their own that every worker consumes whatever ``-Q``/``-X``
select, see :func:`heartbeat_queue` and :func:`outbox_relay_queue`.

Async tasks (:func:`app.workers.runtime.async_task`) need the ``prefork`` or
``solo`` pool; see :mod:`app.workers.runtime`.

In staging and production a worker warns at start-up about verification
adapters still configured as the deterministic mock
(:func:`mock_verification_adapters`): the mock is allowed everywhere, there
is no trained model yet, but it must never go unnoticed.
"""

from __future__ import annotations

import math
from typing import Any

import structlog
from amqp.exceptions import PreconditionFailed
from celery import Celery, bootsteps
from celery.schedules import crontab
from celery.signals import setup_logging, task_postrun, task_prerun, worker_init
from kombu import Connection, Exchange, Queue
from kombu.exceptions import OperationalError

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.moderation import warn_if_mock_image_adapter
from app.workers.base import CircuifTask

logger = structlog.get_logger(__name__)

DEFAULT_QUEUE = "default"
MAINTENANCE_QUEUE = "maintenance"
# Queues of real work: failures in them are dead-lettered.
TASK_QUEUE_NAMES = (DEFAULT_QUEUE, "verification", "fanout", "badges", "outbox", MAINTENANCE_QUEUE)
OUTBOX_RELAY_QUEUE_NAME = "outbox_relay"
HEARTBEAT_QUEUE_NAME = "heartbeat"
# Everything a worker consumes (the ``-Q`` list of a worker serving all queues).
WORKER_QUEUE_NAMES = (*TASK_QUEUE_NAMES, OUTBOX_RELAY_QUEUE_NAME, HEARTBEAT_QUEUE_NAME)

TASK_EXCHANGE = Exchange("circuif", type="direct", durable=True)
DEAD_LETTER_EXCHANGE = Exchange("circuif.dlx", type="fanout", durable=True)
DEAD_LETTER_QUEUE = Queue("circuif.dead_letter", DEAD_LETTER_EXCHANGE, durable=True)

HEARTBEAT_TASK_NAME = f"circuif.{HEARTBEAT_QUEUE_NAME}.record"
RELAY_TASK_NAME = "circuif.outbox.relay"
CLEANUP_TASK_NAME = "circuif.outbox.cleanup"
# Daily outbox cleanup, at a quiet time (UTC).
OUTBOX_CLEANUP_SCHEDULE = crontab(hour=3, minute=17)
# Daily purge of long-expired refresh tokens (auth module, app.workers.maintenance).
REFRESH_TOKEN_PURGE_TASK_NAME = "circuif.maintenance.purge_refresh_tokens"  # noqa: S105 - task name
REFRESH_TOKEN_PURGE_SCHEDULE = crontab(hour=3, minute=47)
# Observation verification (app.workers.verify): the consumer of
# observation.submitted, and the recovery of stuck observations, which runs on
# the maintenance queue every RECONCILE_INTERVAL_SECONDS.
VERIFY_TASK_NAME = "circuif.verification.verify_observation"
RECONCILE_TASK_NAME = "circuif.verification.reconcile"
RECONCILE_INTERVAL_SECONDS = 300.0
# Journal and notifications (app.workers.projections): the agenda and
# notifications event consumers on the default queue, and the daily purge of
# old read notifications on the maintenance queue.
AGENDA_TASK_NAME = "circuif.default.agenda"
NOTIFICATIONS_TASK_NAME = "circuif.default.notifications"
NOTIFICATIONS_PURGE_TASK_NAME = "circuif.maintenance.notifications_purge"
NOTIFICATIONS_PURGE_SCHEDULE = crontab(hour=4, minute=17)
# Heatmap (app.workers.heatmap): the map event consumer, on the default queue.
MAP_TASK_NAME = "circuif.default.map"
# Badges (app.workers.badge): the badge engine's event consumer, on the badges queue.
BADGES_TASK_NAME = "circuif.badges.award"
# Feed (app.workers.fanout): the feed fan-out event consumer, on the fanout queue.
FEED_TASK_NAME = "circuif.fanout.feed"
# Contests (app.workers.contests): the contest entry consumer on the default queue,
# and the lifecycle (time transitions, finalisation) on the maintenance queue every
# contests.lifecycle_interval_seconds.
CONTESTS_TASK_NAME = "circuif.default.contests"
CONTEST_LIFECYCLE_TASK_NAME = "circuif.maintenance.contest_lifecycle"
# Media garbage collection (app.workers.maintenance): orphaned uploads, originals of
# attached media and objects of discarded media, every media.gc_interval_seconds.
MEDIA_GC_TASK_NAME = "circuif.maintenance.media_gc"
# Account (app.workers.account): the erasure of deleted accounts and the location
# preference consumer on the default queue, and the hourly sweep that finishes
# pending erasures on the maintenance queue.
ACCOUNT_ERASURE_TASK_NAME = "circuif.default.account_erasure"
OBSERVATION_PRIVACY_TASK_NAME = "circuif.default.observation_privacy"
ACCOUNT_ERASURE_SWEEP_TASK_NAME = "circuif.maintenance.account_erasure_sweep"
ACCOUNT_ERASURE_SWEEP_SCHEDULE = crontab(minute=37)

# Task modules every worker imports (``--include`` adds more).
TASK_MODULES = (
    "app.workers.heartbeat",
    "app.workers.outbox",
    "app.workers.maintenance",
    "app.workers.verify",
    "app.workers.projections",
    "app.workers.heatmap",
    "app.workers.badge",
    "app.workers.fanout",
    "app.workers.contests",
    "app.workers.account",
)

# Adapter name (``verification.classifier`` / ``external_reference``) of the
# deterministic test doubles.
MOCK_ADAPTER = "mock"


def _task_queue(name: str) -> Queue:
    return Queue(
        name,
        TASK_EXCHANGE,
        routing_key=name,
        durable=True,
        queue_arguments={"x-dead-letter-exchange": DEAD_LETTER_EXCHANGE.name},
    )


def heartbeat_queue(interval_seconds: float) -> Queue:
    """The heartbeat queue: at most one message, never older than one interval.

    A heartbeat is worthless once a newer one exists or once it is older than
    the beat interval, so the queue keeps only the newest message (dropping
    the oldest on overflow) and discards it after one interval. It has no
    dead-letter exchange: expired, displaced or failed heartbeats (e.g. while
    workers are down, or during a Redis outage) must not pile up in
    ``circuif.dead_letter`` and bury the real failures there.
    """
    return Queue(
        HEARTBEAT_QUEUE_NAME,
        TASK_EXCHANGE,
        routing_key=HEARTBEAT_QUEUE_NAME,
        durable=True,
        queue_arguments={
            "x-message-ttl": max(1, math.ceil(interval_seconds * 1000)),
            "x-max-length": 1,
            "x-overflow": "drop-head",
        },
    )


def outbox_relay_queue() -> Queue:
    """The outbox relay queue: at most one waiting relay request, never dead-lettered.

    A relay run publishes every due row, so one waiting request covers any
    number of beat ticks and API kicks: the queue keeps only the newest
    message (dropping the oldest on overflow). Its messages have no expiry
    and the queue no dead-letter exchange; relay failures are logged by the
    task, never sent to ``circuif.dead_letter``. Like the heartbeat queue it is
    replaced when it exists with other arguments (:class:`DeclareOutboxRelayQueue`).
    """
    return Queue(
        OUTBOX_RELAY_QUEUE_NAME,
        TASK_EXCHANGE,
        routing_key=OUTBOX_RELAY_QUEUE_NAME,
        durable=True,
        queue_arguments={"x-max-length": 1, "x-overflow": "drop-head"},
    )


TASK_QUEUES = tuple(_task_queue(name) for name in TASK_QUEUE_NAMES)
# Exact names are matched before the patterns (celery.app.routes.MapRoute).
TASK_ROUTES = {
    RELAY_TASK_NAME: {"queue": OUTBOX_RELAY_QUEUE_NAME},
    CLEANUP_TASK_NAME: {"queue": MAINTENANCE_QUEUE},
    RECONCILE_TASK_NAME: {"queue": MAINTENANCE_QUEUE},
    NOTIFICATIONS_PURGE_TASK_NAME: {"queue": MAINTENANCE_QUEUE},
    CONTEST_LIFECYCLE_TASK_NAME: {"queue": MAINTENANCE_QUEUE},
    MEDIA_GC_TASK_NAME: {"queue": MAINTENANCE_QUEUE},
    ACCOUNT_ERASURE_SWEEP_TASK_NAME: {"queue": MAINTENANCE_QUEUE},
    **{
        f"circuif.{name}.*": {"queue": name} for name in WORKER_QUEUE_NAMES if name != DEFAULT_QUEUE
    },
}


def declare_replacing_on_mismatch(connection: Connection, queue: Queue) -> bool:
    """Declare ``queue``; if it exists with other arguments, delete and redeclare it.

    Only for queues whose messages are disposable: the replaced queue's
    messages are lost. Returns whether the queue was replaced.
    """
    with connection.channel() as channel:
        try:
            queue(channel).declare()
        except PreconditionFailed:
            # RabbitMQ refuses to change the arguments of an existing queue
            # (and closes the channel), so fall through to replace it.
            pass
        else:
            return False
    with connection.channel() as channel:
        bound = queue(channel)
        bound.delete()
        bound.declare()
    return True


class DeclareDeadLetterTopology(bootsteps.StartStopStep):
    """Declare the dead-letter exchange/queue whenever the consumer (re)connects."""

    requires = ("celery.worker.consumer.connection:Connection",)

    def start(self, parent: Any) -> None:
        DEAD_LETTER_QUEUE(parent.connection).declare()


class ConsumeHeartbeatQueue(bootsteps.StartStopStep):
    """Make every worker consume the heartbeat queue, declared with current arguments.

    The heartbeat proves that workers are alive, so every worker consumes its
    queue whatever ``-Q``/``-X`` select. RabbitMQ queue arguments are
    immutable: after a change of ``heartbeat_interval_seconds`` (the
    ``x-message-ttl``) declaring the queue fails with ``PRECONDITION_FAILED``,
    which would stop every worker from starting. The queue only ever holds one
    disposable heartbeat, so it is replaced instead. Worker steps start before
    the consumer (the last step), hence before it declares the queue.

    This runs once per worker start, not on every reconnect, so workers of two
    settings never keep replacing each other's queue: during a rolling change
    of the interval the old workers lose their heartbeat consumer and exit
    with ``PRECONDITION_FAILED`` when they redeclare the queue (their
    unacknowledged tasks are redelivered), and the new ones prevail. Beat
    publishes no heartbeat until it runs with the workers' interval.
    """

    def __init__(self, parent: Any, **kwargs: Any) -> None:
        super().__init__(parent, **kwargs)
        queues = parent.app.amqp.queues
        queues.select_add(queues[HEARTBEAT_QUEUE_NAME])

    def start(self, parent: Any) -> None:
        queue = parent.app.amqp.queues[HEARTBEAT_QUEUE_NAME]
        with parent.app.connection_for_write() as connection:
            try:
                connection.ensure_connection(max_retries=0)
            except (OperationalError, *connection.connection_errors) as exc:
                # The consumer retries connecting on its own; the queue is
                # checked again when the worker restarts.
                logger.warning("heartbeat_queue_not_checked", error=str(exc))
                return
            if declare_replacing_on_mismatch(connection, queue):
                logger.warning(
                    "heartbeat_queue_replaced",
                    queue=queue.name,
                    arguments=queue.queue_arguments,
                    reason="queue arguments changed",
                )


class DeclareOutboxRelayQueue(bootsteps.StartStopStep):
    """Make every worker consume the outbox relay queue, declared with current arguments.

    Every relay request (beat ticks, API kicks, the pipeline's and the
    reconcile's kicks) goes to this queue, and nothing else publishes the
    outbox: a worker started with a ``-Q`` list that lacks it would leave
    every event ``pending``. Like the heartbeat queue it is therefore
    consumed by every worker whatever ``-Q``/``-X`` select; one waiting
    message at most and short runs make that cheap.

    Its single waiting message is disposable (the next beat tick sends
    another), so a queue left with other arguments by an earlier release is
    replaced instead of making every publish and consumer fail with
    ``PRECONDITION_FAILED``. Runs once per worker start, before the consumer.
    """

    def __init__(self, parent: Any, **kwargs: Any) -> None:
        super().__init__(parent, **kwargs)
        queues = parent.app.amqp.queues
        queues.select_add(queues[OUTBOX_RELAY_QUEUE_NAME])

    def start(self, parent: Any) -> None:
        queue = parent.app.amqp.queues[OUTBOX_RELAY_QUEUE_NAME]
        with parent.app.connection_for_write() as connection:
            try:
                connection.ensure_connection(max_retries=0)
            except (OperationalError, *connection.connection_errors) as exc:
                logger.warning("outbox_relay_queue_not_checked", error=str(exc))
                return
            if declare_replacing_on_mismatch(connection, queue):
                logger.warning(
                    "outbox_relay_queue_replaced",
                    queue=queue.name,
                    arguments=queue.queue_arguments,
                    reason="queue arguments changed",
                )


def beat_schedule(settings: Settings) -> dict[str, dict[str, Any]]:
    """Periodic tasks. None of them sets a per-message expiry: the heartbeat
    and relay queues bound their own backlog (one message each)."""
    return {
        "worker-heartbeat": {
            "task": HEARTBEAT_TASK_NAME,
            "schedule": settings.broker.heartbeat_interval_seconds,
        },
        "outbox-relay": {
            "task": RELAY_TASK_NAME,
            "schedule": settings.outbox.relay_interval_seconds,
        },
        "outbox-cleanup": {
            "task": CLEANUP_TASK_NAME,
            "schedule": OUTBOX_CLEANUP_SCHEDULE,
        },
        "refresh-token-purge": {
            "task": REFRESH_TOKEN_PURGE_TASK_NAME,
            "schedule": REFRESH_TOKEN_PURGE_SCHEDULE,
        },
        "verification-reconcile": {
            "task": RECONCILE_TASK_NAME,
            "schedule": RECONCILE_INTERVAL_SECONDS,
        },
        "notifications-purge": {
            "task": NOTIFICATIONS_PURGE_TASK_NAME,
            "schedule": NOTIFICATIONS_PURGE_SCHEDULE,
        },
        "contest-lifecycle": {
            "task": CONTEST_LIFECYCLE_TASK_NAME,
            "schedule": settings.contests.lifecycle_interval_seconds,
        },
        "media-gc": {
            "task": MEDIA_GC_TASK_NAME,
            "schedule": float(settings.media.gc_interval_seconds),
        },
        "account-erasure-sweep": {
            "task": ACCOUNT_ERASURE_SWEEP_TASK_NAME,
            "schedule": ACCOUNT_ERASURE_SWEEP_SCHEDULE,
        },
    }


def create_celery_app(settings: Settings | None = None) -> Celery[CircuifTask]:
    settings = settings or get_settings()
    broker = settings.broker
    app = Celery("circuif", include=list(TASK_MODULES), task_cls=CircuifTask)
    app.conf.update(
        broker_url=broker.url,
        broker_connection_retry_on_startup=True,
        broker_transport_options={"confirm_publish": True},
        result_backend=broker.result_backend,
        result_expires=broker.result_expires_seconds,
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        result_accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_acks_late=True,
        task_acks_on_failure=False,
        task_acks_on_timeout=True,
        task_reject_on_worker_lost=True,
        task_retry_on_worker_lost=True,
        task_default_delivery_mode="persistent",
        task_soft_time_limit=broker.task_soft_time_limit_seconds,
        task_time_limit=broker.task_time_limit_seconds,
        task_queues=(
            *TASK_QUEUES,
            outbox_relay_queue(),
            heartbeat_queue(broker.heartbeat_interval_seconds),
        ),
        task_default_queue=DEFAULT_QUEUE,
        task_default_exchange=TASK_EXCHANGE.name,
        task_default_exchange_type=TASK_EXCHANGE.type,
        task_default_routing_key=DEFAULT_QUEUE,
        task_routes=TASK_ROUTES,
        worker_prefetch_multiplier=1,
        # With acks_late, a task still running when the broker connection
        # drops will be redelivered; cancel it instead of running it twice.
        worker_cancel_long_running_tasks_on_connection_loss=True,
        worker_hijack_root_logger=False,
        beat_schedule=beat_schedule(settings),
    )
    app.steps["consumer"].add(DeclareDeadLetterTopology)
    app.steps["worker"].add(ConsumeHeartbeatQueue)
    app.steps["worker"].add(DeclareOutboxRelayQueue)
    return app


celery_app = create_celery_app()


def mock_verification_adapters(settings: Settings) -> list[str]:
    """The verification adapter settings that select the deterministic mock."""
    adapters = {
        "verification.classifier": settings.verification.classifier,
        "verification.external_reference": settings.verification.external_reference,
    }
    return [name for name, value in adapters.items() if value == MOCK_ADAPTER]


def warn_about_mock_adapters(settings: Settings) -> list[str]:
    """Log a warning per mock adapter in staging/production; return their names."""
    if not settings.is_production_like:
        return []
    names = mock_verification_adapters(settings)
    for name in names:
        logger.warning(
            "verification_mock_adapter_in_use",
            setting=name,
            environment=settings.environment.value,
            consequence="results are deterministic test values, not a real assessment",
        )
    return names


@worker_init.connect
def _check_verification_adapters(**_: Any) -> None:
    settings = get_settings()
    warn_about_mock_adapters(settings)
    warn_if_mock_image_adapter(settings)


@setup_logging.connect
def _configure_worker_logging(**_: Any) -> None:
    # Connecting to this signal stops Celery from configuring logging itself.
    configure_logging(get_settings())


@task_prerun.connect
def _bind_task_context(task_id: str | None = None, task: Any = None, **_: Any) -> None:
    structlog.contextvars.bind_contextvars(task_id=task_id, task_name=getattr(task, "name", None))


@task_postrun.connect
def _unbind_task_context(**_: Any) -> None:
    structlog.contextvars.unbind_contextvars("task_id", "task_name")
