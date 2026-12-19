"""Journal and notification tasks (thin wrappers around the module consumers).

* ``circuif.default.agenda`` (queue ``default``): the ``agenda`` consumer of
  ``observation.verified``, ``observation.deleted`` and
  ``observation.verification_revoked``
  (:func:`app.modules.agenda.consumers.handle`).
* ``circuif.default.notifications`` (queue ``default``): the
  ``notifications`` consumer of ``observation.verified``,
  ``observation.rejected``, ``observation.review_requested``,
  ``observation.verification_revoked``, ``badge.awarded`` and
  ``contest.finalized`` (:func:`app.modules.notifications.consumers.handle`).

The outbox relay sends both ``kwargs={"envelope": ...}``. A transient outage
makes the handler raise ``RetryRequested``; the task then retries with the
same envelope after ``outbox.retry_base_seconds`` (at most
``outbox.max_attempts`` times). A malformed envelope or an event type the
consumer does not handle is rejected without requeue (dead-lettered).

* ``circuif.maintenance.notifications_purge`` (queue ``maintenance``, beat
  entry ``notifications-purge`` daily at 04:17 UTC): deletes read
  notifications older than ``notifications.retention_days``
  (:func:`app.modules.notifications.service.purge_read_notifications`).
  Like the verification reconcile it never fails: a plain task whose body
  runs the coroutine under the task's time budget and logs every error
  (type only) instead of raising, so it is never retried and never
  dead-lettered; the next day's run deletes what is still due.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import structlog

from app.core.config import get_settings
from app.core.db import db
from app.modules.agenda.consumers import handle as handle_agenda_event
from app.modules.notifications.consumers import handle as handle_notification_event
from app.modules.notifications.service import purge_read_notifications
from app.workers.celery_app import (
    AGENDA_TASK_NAME,
    NOTIFICATIONS_PURGE_TASK_NAME,
    NOTIFICATIONS_TASK_NAME,
    celery_app,
)
from app.workers.runtime import async_task, coroutine_budget, run_async

__all__ = [
    "agenda",
    "notifications",
    "notifications_purge",
    "purge_run",
]

logger = structlog.get_logger(__name__)

_settings = get_settings()


@async_task(AGENDA_TASK_NAME, ignore_result=True, max_retries=_settings.outbox.max_attempts)
async def agenda(envelope: dict[str, Any]) -> None:
    """Apply one observation event to the discovery journal."""
    await handle_agenda_event(envelope)


@async_task(NOTIFICATIONS_TASK_NAME, ignore_result=True, max_retries=_settings.outbox.max_attempts)
async def notifications(envelope: dict[str, Any]) -> None:
    """Create the in-app notifications of one event."""
    await handle_notification_event(envelope)


async def purge_run() -> int:
    """One purge run over the process' database; returns the number of rows deleted."""
    retention_days = get_settings().notifications.retention_days
    deleted = await purge_read_notifications(
        db.sessionmaker, older_than=timedelta(days=retention_days)
    )
    logger.info("notifications_purge_completed", deleted=deleted, retention_days=retention_days)
    return deleted


@celery_app.task(name=NOTIFICATIONS_PURGE_TASK_NAME, bind=True, ignore_result=True)
def notifications_purge(self: Any) -> int:
    """Delete old read notifications; never raises (see the module docstring)."""
    budget = coroutine_budget(self)
    try:
        deleted: int = run_async(purge_run(), timeout=budget)
    except Exception as exc:
        logger.warning("notifications_purge_failed", error_type=type(exc).__name__)
        return 0
    return deleted
