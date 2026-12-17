"""Maintenance tasks of the auth module (queue ``maintenance``).

``circuif.maintenance.purge_refresh_tokens`` runs daily (beat entry
``refresh-token-purge``) and deletes refresh tokens whose ``expires_at`` is
more than :data:`~app.modules.auth.service.REFRESH_TOKEN_RETENTION` (30
days) in the past, in bounded batches (each its own short transaction). A
token is unusable once expired; the retention only keeps recent rows for
diagnosing reuse. The task is idempotent: a run that is interrupted or
repeated simply deletes what is still due.
"""

from __future__ import annotations

import structlog

from app.core.db import db
from app.modules.auth.service import REFRESH_TOKEN_RETENTION, purge_expired_refresh_tokens
from app.workers.celery_app import REFRESH_TOKEN_PURGE_TASK_NAME
from app.workers.runtime import async_task

logger = structlog.get_logger(__name__)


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
