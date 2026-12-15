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

The worker heartbeat (:mod:`app.workers.heartbeat`) has a queue of its own
that every worker consumes, see :func:`heartbeat_queue`.
"""

from __future__ import annotations

import math
from typing import Any

import structlog
from amqp.exceptions import PreconditionFailed
from celery import Celery, bootsteps
from celery.signals import setup_logging, task_postrun, task_prerun
from kombu import Connection, Exchange, Queue
from kombu.exceptions import OperationalError

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.workers.base import CircuifTask

logger = structlog.get_logger(__name__)

DEFAULT_QUEUE = "default"
# Queues of real work: failures in them are dead-lettered.
TASK_QUEUE_NAMES = (DEFAULT_QUEUE, "verification", "fanout", "badges", "outbox", "maintenance")
HEARTBEAT_QUEUE_NAME = "heartbeat"
# Everything a worker consumes (the ``-Q`` list of a worker serving all queues).
WORKER_QUEUE_NAMES = (*TASK_QUEUE_NAMES, HEARTBEAT_QUEUE_NAME)

TASK_EXCHANGE = Exchange("circuif", type="direct", durable=True)
DEAD_LETTER_EXCHANGE = Exchange("circuif.dlx", type="fanout", durable=True)
DEAD_LETTER_QUEUE = Queue("circuif.dead_letter", DEAD_LETTER_EXCHANGE, durable=True)

HEARTBEAT_TASK_NAME = f"circuif.{HEARTBEAT_QUEUE_NAME}.record"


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


TASK_QUEUES = tuple(_task_queue(name) for name in TASK_QUEUE_NAMES)
TASK_ROUTES = {
    f"circuif.{name}.*": {"queue": name} for name in WORKER_QUEUE_NAMES if name != DEFAULT_QUEUE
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


def create_celery_app(settings: Settings | None = None) -> Celery[CircuifTask]:
    settings = settings or get_settings()
    broker = settings.broker
    app = Celery("circuif", include=["app.workers.heartbeat"], task_cls=CircuifTask)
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
        task_queues=(*TASK_QUEUES, heartbeat_queue(broker.heartbeat_interval_seconds)),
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
        # Heartbeats need no per-message expiry: the heartbeat queue's own
        # TTL drops them without dead-lettering.
        beat_schedule={
            "worker-heartbeat": {
                "task": HEARTBEAT_TASK_NAME,
                "schedule": broker.heartbeat_interval_seconds,
            }
        },
    )
    app.steps["consumer"].add(DeclareDeadLetterTopology)
    app.steps["worker"].add(ConsumeHeartbeatQueue)
    return app


celery_app = create_celery_app()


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
