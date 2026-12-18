"""Contest tasks.

* ``circuif.default.contests`` (queue ``default``) is the ``contests``
  consumer of ``observation.verified``, ``observation.deleted`` and
  ``observation.verification_revoked``: the outbox relay sends it
  ``kwargs={"envelope": ...}`` and its body runs
  :func:`app.modules.contests.consumers.handle`, which enters verified
  observations into the contests their owners joined and removes the
  entries of deleted or revoked ones. A transient outage makes the handler
  raise ``RetryRequested`` and the task retries itself with the same
  envelope after ``outbox.retry_base_seconds`` (``max_retries =
  outbox.max_attempts``); an envelope it cannot handle is rejected without
  requeue (dead-lettered). The handler is idempotent by event id.

* ``circuif.maintenance.contest_lifecycle`` (queue ``maintenance``, beat
  entry ``contest-lifecycle`` every ``contests.lifecycle_interval_seconds``)
  moves contests between ``scheduled``, ``active`` and ``finished`` and
  finalises finished contests once their grace period is over
  (:func:`app.modules.contests.lifecycle.run_lifecycle`), kicking the outbox
  relay after every ``contest.finalized`` it records. Like the verification
  reconcile it never fails: a plain task whose body runs the coroutine under
  the task's time budget and logs every error (type only) instead of
  raising, so it is never retried and never dead-lettered; the next tick
  does what is still due. A run starts no new finalisation
  :data:`LIFECYCLE_STOP_MARGIN_SECONDS` before its budget ends.
"""

from __future__ import annotations

import time
from typing import Any, Final

import structlog

from app.core.config import get_settings
from app.core.db import db
from app.modules.contests.consumers import handle
from app.modules.contests.lifecycle import LifecycleReport, run_lifecycle
from app.workers.celery_app import CONTEST_LIFECYCLE_TASK_NAME, CONTESTS_TASK_NAME, celery_app
from app.workers.runtime import async_task, coroutine_budget, run_async

__all__ = ["contest_lifecycle", "lifecycle_run", "record_contest_entries"]

logger = structlog.get_logger(__name__)

_settings = get_settings()

# No finalisation starts this long before the run's time budget ends.
LIFECYCLE_STOP_MARGIN_SECONDS: Final = 10.0


@async_task(CONTESTS_TASK_NAME, ignore_result=True, max_retries=_settings.outbox.max_attempts)
async def record_contest_entries(envelope: dict[str, Any]) -> None:
    """Apply one observation event to contest entries and scores."""
    await handle(envelope)


def stop_after(budget_seconds: float) -> float:
    """Seconds after which a run with ``budget_seconds`` starts no new finalisation."""
    if budget_seconds > 2 * LIFECYCLE_STOP_MARGIN_SECONDS:
        return budget_seconds - LIFECYCLE_STOP_MARGIN_SECONDS
    return budget_seconds / 2


async def lifecycle_run(*, budget_seconds: float | None = None) -> dict[str, int]:
    """One lifecycle run over the process' database; returns its counts."""
    deadline = None if budget_seconds is None else time.monotonic() + stop_after(budget_seconds)
    report = await run_lifecycle(db.sessionmaker, settings=get_settings(), deadline=deadline)
    counts = report.as_dict()
    if any(counts.values()):
        logger.info("contest_lifecycle_completed", **counts)
    return counts


@celery_app.task(name=CONTEST_LIFECYCLE_TASK_NAME, bind=True, ignore_result=True)
def contest_lifecycle(self: Any) -> dict[str, int]:
    """Apply contest time transitions and finalisations; never raises (see the docstring)."""
    budget = coroutine_budget(self)
    try:
        counts: dict[str, int] = run_async(lifecycle_run(budget_seconds=budget), timeout=budget)
    except Exception as exc:
        logger.warning("contest_lifecycle_failed", error_type=type(exc).__name__)
        return LifecycleReport(failures=1).as_dict()
    return counts
