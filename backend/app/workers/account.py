"""Account tasks (thin wrappers around the settings and observations consumers).

* ``circuif.default.account_erasure`` (queue ``default``): the ``account``
  consumer of ``user.deleted`` (:func:`app.modules.settings.consumers.handle`).
  Erases a deleted account's data in ordered, batched, idempotent steps
  (:mod:`app.modules.settings.erasure`); a run cut by its time budget, the
  settle delay or a held runner lock retry the task with the same envelope
  (``max_retries = account.erasure_max_runs``).
* ``circuif.default.observation_privacy`` (queue ``default``): the
  ``observation_privacy`` consumer of ``user.location_preference_applied``
  (:func:`app.modules.observations.consumers.handle`): applies the user's
  current location preference to their existing observations
  (``max_retries = outbox.max_attempts``).
* ``circuif.maintenance.account_erasure_sweep`` (queue ``maintenance``, beat
  entry ``account-erasure-sweep`` hourly at minute 37): finishes the erasure
  of accounts deleted more than ``account.erasure_sweep_grace_minutes`` ago
  whose ``erased_at`` is still unset (an erasure task dead-lettered or never
  delivered), at most ``account.erasure_sweep_max_users`` per run. Like the
  other beat tasks it never fails: a plain task whose body runs the coroutine
  under the task's time budget and logs every error (type only) instead of
  raising, so it is never retried and never dead-lettered.

A transient outage makes a consumer raise ``RetryRequested``; a malformed
envelope or an event type the consumer does not handle is rejected without
requeue (dead-lettered).
"""

from __future__ import annotations

from typing import Any

import structlog

from app.core.config import get_settings
from app.core.db import db
from app.core.redis import redis_manager
from app.modules.feed.timeline import TimelineStore
from app.modules.observations.consumers import handle as handle_privacy_event
from app.modules.settings.consumers import handle as handle_account_event
from app.modules.settings.erasure import SweepReport, sweep_pending_erasures
from app.workers.celery_app import (
    ACCOUNT_ERASURE_SWEEP_TASK_NAME,
    ACCOUNT_ERASURE_TASK_NAME,
    OBSERVATION_PRIVACY_TASK_NAME,
    celery_app,
)
from app.workers.runtime import async_task, coroutine_budget, run_async

__all__ = ["account_erasure", "account_erasure_sweep", "observation_privacy", "sweep_run"]

logger = structlog.get_logger(__name__)

_settings = get_settings()

# A sweep without a soft time limit still bounds its own work (the schedule is hourly).
_UNLIMITED_SWEEP_BUDGET_SECONDS = 300.0


@async_task(
    ACCOUNT_ERASURE_TASK_NAME, ignore_result=True, max_retries=_settings.account.erasure_max_runs
)
async def account_erasure(envelope: dict[str, Any]) -> None:
    """Erase the data of one deleted account."""
    await handle_account_event(envelope)


@async_task(
    OBSERVATION_PRIVACY_TASK_NAME, ignore_result=True, max_retries=_settings.outbox.max_attempts
)
async def observation_privacy(envelope: dict[str, Any]) -> None:
    """Apply a user's location preference to their existing observations."""
    await handle_privacy_event(envelope)


async def sweep_run(*, budget_seconds: float) -> dict[str, int]:
    """One sweep over the process' database and Redis; returns its counts."""
    settings = get_settings()
    redis = redis_manager.client
    report = await sweep_pending_erasures(
        session_factory=db.sessionmaker,
        settings=settings,
        feed_store=TimelineStore(
            redis, key_prefix=redis_manager.key_prefix, settings=settings.feed
        ),
        redis=redis,
        budget_seconds=budget_seconds,
    )
    counts = report.as_dict()
    if any(counts.values()):
        logger.info("account_erasure_sweep_completed", **counts)
    return counts


@celery_app.task(name=ACCOUNT_ERASURE_SWEEP_TASK_NAME, bind=True, ignore_result=True)
def account_erasure_sweep(self: Any) -> dict[str, int]:
    """Finish pending erasures; never raises (see the module docstring)."""
    budget = coroutine_budget(self)
    try:
        counts: dict[str, int] = run_async(
            sweep_run(budget_seconds=budget or _UNLIMITED_SWEEP_BUDGET_SECONDS), timeout=budget
        )
    except Exception as exc:
        logger.warning("account_erasure_sweep_failed", error_type=type(exc).__name__)
        return SweepReport().as_dict()
    return counts
