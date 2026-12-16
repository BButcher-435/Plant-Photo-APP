"""Outbox tasks: the relay (``circuif.outbox.relay``) and the daily cleanup.

``circuif.outbox.relay`` runs on the dedicated ``outbox_relay`` queue (at
most one waiting message, no dead-lettering) every
``outbox.relay_interval_seconds`` (beat) and when the API or a worker kicks
it after committing events. It never fails: every error is logged at warning
level and the next tick retries, so relay problems never reach
``circuif.dead_letter``.

``circuif.outbox.cleanup`` runs daily on ``maintenance``: it deletes
published outbox rows older than ``outbox.published_retention_days`` and
consumer idempotency markers older than ``outbox.processed_retention_days``
in bounded batches. Dead rows are kept for inspection.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import structlog

from app.core.config import get_settings
from app.core.db import db
from app.events.outbox import purge_processed_events, purge_published_events
from app.events.publisher import CeleryDispatcher, relay_once
from app.workers.celery_app import CLEANUP_TASK_NAME, RELAY_TASK_NAME, celery_app
from app.workers.runtime import async_task, coroutine_budget, run_async

logger = structlog.get_logger(__name__)


async def relay_outbox() -> int:
    """One relay run over the process' database; returns the rows published."""
    settings = get_settings()
    return await relay_once(
        db.sessionmaker,
        CeleryDispatcher(),
        batch_size=settings.outbox.relay_batch_size,
        settings=settings.outbox,
    )


@celery_app.task(name=RELAY_TASK_NAME, bind=True, ignore_result=True)
def relay(self: Any) -> int:
    """Publish due outbox rows; never raises (see the module docstring)."""
    try:
        published = run_async(relay_outbox(), timeout=coroutine_budget(self))
    except Exception as exc:
        logger.warning("outbox_relay_failed", error_type=type(exc).__name__)
        return 0
    if published:
        logger.info("outbox_relay_published", count=published)
    return published


@async_task(CLEANUP_TASK_NAME, ignore_result=True)
async def cleanup_outbox() -> dict[str, int]:
    """Delete old published outbox rows and processed-event markers."""
    settings = get_settings().outbox
    published = await purge_published_events(
        db.sessionmaker, older_than=timedelta(days=settings.published_retention_days)
    )
    processed = await purge_processed_events(
        db.sessionmaker, older_than=timedelta(days=settings.processed_retention_days)
    )
    logger.info(
        "outbox_cleanup_completed", published_deleted=published, processed_deleted=processed
    )
    return {"published_deleted": published, "processed_deleted": processed}
