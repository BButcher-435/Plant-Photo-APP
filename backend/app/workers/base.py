"""Project base task: hard time-limit kills are dead-lettered, not dropped.

Every failure path of a task ends in ``circuif.dead_letter`` (see
:mod:`app.workers.celery_app`) except one that Celery handles specially: a
task killed by the hard time limit (``task_time_limit``). With
``task_acks_on_timeout=True`` Celery acknowledges such a message, so it simply
vanishes from the broker; with ``False`` it is requeued and, being likely to
hang again, loops forever. Neither is acceptable for work whose event the
outbox has already marked as published: a verification task that hangs on an
external source would leave no message to inspect or replay.

:class:`DeadLetterOnTimeoutRequest` rejects that message without requeue
instead, so RabbitMQ dead-letters it like any other failure. The override
lives in ``on_failure`` rather than ``on_timeout``: the prefork pool reports
the hard timeout to ``on_failure`` first, which acknowledges the message, and
a message can be settled only once.
"""

from __future__ import annotations

from typing import Any

from billiard.einfo import ExceptionWithTraceback  # type: ignore[attr-defined]  # not in the stubs
from celery import Task
from celery.exceptions import TimeLimitExceeded
from celery.worker.request import Request

DEAD_LETTER_ON_TIMEOUT_REQUEST = "app.workers.base:DeadLetterOnTimeoutRequest"


class DeadLetterOnTimeoutRequest(Request):
    """Worker-side request that dead-letters tasks killed by the hard time limit."""

    def on_failure(
        self, exc_info: Any, send_failed_event: bool = True, return_ok: bool = False
    ) -> None:
        exc = exc_info.exception
        # Exceptions raised outside the task body (the pool's TimeLimitExceeded)
        # arrive wrapped by billiard.
        if isinstance(exc, ExceptionWithTraceback):
            exc = exc.exc
        if isinstance(exc, TimeLimitExceeded) and self.task.acks_late:
            # Settle the message first: the acknowledge (acks_on_timeout) or
            # requeue that the base class would issue becomes a no-op.
            self.reject(requeue=False)
        super().on_failure(exc_info, send_failed_event=send_failed_event, return_ok=return_ok)


class CircuifTask(Task[Any, Any]):
    """Default base class of every task of the Circuif Celery app."""

    Request = DEAD_LETTER_ON_TIMEOUT_REQUEST
