"""Maintenance tasks of the auth and media modules (queue ``maintenance``).

``circuif.maintenance.purge_refresh_tokens`` runs daily (beat entry
``refresh-token-purge``) and deletes refresh tokens whose ``expires_at`` is
more than :data:`~app.modules.auth.service.REFRESH_TOKEN_RETENTION` (30
days) in the past, in bounded batches (each its own short transaction). A
token is unusable once expired; the retention only keeps recent rows for
diagnosing reuse. The task is idempotent: a run that is interrupted or
repeated simply deletes what is still due.

``circuif.maintenance.media_gc`` runs every ``media.gc_interval_seconds``
(beat entry ``media-gc``) and is the only place objects of discarded media
are deleted. Each tick runs three bounded jobs in order: discard post,
message and avatar uploads never attached within
``media.orphan_grace_seconds``
(:func:`~app.modules.media.service.discard_orphaned_media`), delete the
EXIF-bearing originals of attached media
(:func:`~app.modules.media.service.purge_attached_originals`), and delete
the objects of discarded media
(:func:`~app.modules.media.service.purge_discarded_media`). Like the contest
lifecycle it never fails: a plain task whose body runs the coroutine under
the task's time budget and logs every error (type only) instead of raising,
so it is never retried and never dead-lettered; the next tick does what is
still due.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from app.core.config import Settings, get_settings
from app.core.db import db
from app.modules.auth.service import REFRESH_TOKEN_RETENTION, purge_expired_refresh_tokens
from app.modules.media.service import (
    discard_orphaned_media,
    purge_attached_originals,
    purge_discarded_media,
)
from app.workers.celery_app import MEDIA_GC_TASK_NAME, REFRESH_TOKEN_PURGE_TASK_NAME, celery_app
from app.workers.runtime import async_task, coroutine_budget, run_async

__all__ = ["media_gc", "media_gc_run", "purge_refresh_tokens"]

logger = structlog.get_logger(__name__)

_FAILED_RUN: dict[str, int] = {"discarded": 0, "originals_purged": 0, "objects_purged": 0}


@async_task(REFRESH_TOKEN_PURGE_TASK_NAME, ignore_result=True)
async def purge_refresh_tokens() -> int:
    """Delete long-expired refresh tokens; returns the number deleted."""
    deleted = await purge_expired_refresh_tokens(
        db.sessionmaker, older_than=REFRESH_TOKEN_RETENTION
    )
    logger.info(
        "refresh_token_purge_completed",
        deleted=deleted,
        retention_days=REFRESH_TOKEN_RETENTION.days,
    )
    return deleted


async def media_gc_run(settings: Settings | None = None) -> dict[str, int]:
    """One media GC tick over the process' database; returns its counts."""
    settings = settings or get_settings()
    media = settings.media
    now = datetime.now(UTC)
    discarded = await discard_orphaned_media(
        db.sessionmaker,
        created_before=now - timedelta(seconds=media.orphan_grace_seconds),
        batch_size=media.gc_batch_size,
    )
    originals = await purge_attached_originals(
        db.sessionmaker,
        attached_before=now - timedelta(seconds=media.gc_interval_seconds),
        batch_size=media.gc_batch_size,
    )
    objects = await purge_discarded_media(db.sessionmaker, batch_size=media.gc_batch_size)
    counts = {"discarded": discarded, "originals_purged": originals, "objects_purged": objects}
    if any(counts.values()):
        logger.info("media_gc_completed", **counts)
    return counts


@celery_app.task(name=MEDIA_GC_TASK_NAME, bind=True, ignore_result=True)
def media_gc(self: Any) -> dict[str, int]:
    """Discard orphaned uploads and purge stored objects; never raises (see the docstring)."""
    budget = coroutine_budget(self)
    try:
        counts: dict[str, int] = run_async(media_gc_run(), timeout=budget)
    except Exception as exc:
        logger.warning("media_gc_failed", error_type=type(exc).__name__)
        return dict(_FAILED_RUN)
    return counts
