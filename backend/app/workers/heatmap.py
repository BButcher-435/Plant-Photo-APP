"""Heatmap projection task.

``circuif.default.map`` (default queue) is the ``map`` consumer of
``observation.verified``, ``observation.deleted`` and
``observation.verification_revoked``: the outbox relay sends it
``kwargs={"envelope": ...}`` and its body runs
:func:`app.modules.map.consumers.handle`, which records or removes the
observation's heatmap contribution and recomputes the affected
``heatmap_cells`` rows. A transient outage makes the handler raise
``RetryRequested`` and the task retries itself with the same envelope after
``outbox.retry_base_seconds`` (``max_retries = outbox.max_attempts``); an
envelope it cannot handle is rejected without requeue (dead-lettered). The
handler is idempotent by event id, so redeliveries are harmless.
"""

from __future__ import annotations

from typing import Any

from app.core.config import get_settings
from app.modules.map.consumers import handle
from app.workers.celery_app import MAP_TASK_NAME
from app.workers.runtime import async_task

__all__ = ["update_heatmap"]

_settings = get_settings()


@async_task(MAP_TASK_NAME, ignore_result=True, max_retries=_settings.outbox.max_attempts)
async def update_heatmap(envelope: dict[str, Any]) -> None:
    """Apply one observation event to the heatmap ledger and counts."""
    await handle(envelope)
