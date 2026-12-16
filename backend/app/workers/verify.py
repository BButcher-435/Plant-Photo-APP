"""Observation verification tasks.

``circuif.verification.verify_observation`` (queue ``verification``) is the
``verification`` consumer of ``observation.submitted``: the outbox relay sends
it ``kwargs={"envelope": ...}``. Its body runs one attempt of the pipeline
(:func:`app.modules.observations.verification.pipeline.handle_observation_submitted`).
A transient outage makes the handler raise ``RetryRequested``; the task then
retries itself with the same envelope after the requested backoff
(``max_retries = verification.max_attempts``). A malformed envelope is
rejected without requeue (dead-lettered). Soft and hard time limits come from
``broker.task_soft_time_limit_seconds`` / ``task_time_limit_seconds``.

``circuif.verification.reconcile`` (queue ``maintenance``, beat entry
``verification-reconcile`` every 5 minutes) recovers observations stuck in
``pending``/``processing`` and photos left in the wrong bucket
(:func:`~app.modules.observations.verification.pipeline.reconcile_verifications`).
Like the outbox relay it never fails: it is a plain task whose body wraps
``run_async`` itself, so every error, including the time budget running out
(``SoftTimeLimitExceeded`` raised by ``run_async`` or Celery's soft-limit
signal), is logged and the next tick retries; it never fills
``circuif.dead_letter``. The run also stops starting new work
:data:`RECONCILE_STOP_MARGIN_SECONDS` before its budget, so a long backlog
is worked off over several ticks instead of being cut off.

Worker start-up (``worker_init``, before the pool forks) loads the
classifier, the external reference source and the moderation stages once
(:func:`~app.modules.observations.verification.pipeline.default_deps`; pool
children inherit them). A configuration that cannot be loaded stops the
worker at start-up instead of failing every observation later. The warning
about the mock adapters in staging/production is logged by
:mod:`app.workers.celery_app`.

The failure hook of the verify task only logs (it may run in the prefork
parent and Celery may call it more than once); recovery is the reconcile
task's job.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Mapping
from typing import Any, Final

import structlog
from celery.signals import worker_init

from app.core.config import get_settings
from app.core.db import db
from app.events.publisher import PUBLISH_RETRY_POLICY, PUBLISH_TIMEOUT_SECONDS
from app.modules.observations.verification.pipeline import (
    ReconcileReport,
    default_deps,
    handle_observation_submitted,
    reconcile_verifications,
)
from app.modules.observations.verification.rules import PluginLoadError
from app.workers.celery_app import RECONCILE_TASK_NAME, VERIFY_TASK_NAME, celery_app
from app.workers.runtime import async_task, coroutine_budget, run_async

__all__ = [
    "handle_observation_submitted",
    "reconcile",
    "reconcile_run",
    "send_verify_task",
    "verify_observation",
]

logger = structlog.get_logger(__name__)

_settings = get_settings()

# A reconcile run starts no new work this long before its time budget ends,
# leaving time to save the photo sweep position and return its counts.
RECONCILE_STOP_MARGIN_SECONDS: Final = 10.0


def send_verify_task(task_name: str, envelope: dict[str, Any], task_id: str) -> None:
    """Publish a verify task (blocking; publisher confirms, bounded like the relay's)."""
    celery_app.send_task(
        task_name,
        kwargs={"envelope": envelope},
        task_id=task_id,
        ignore_result=True,
        retry=True,
        retry_policy=PUBLISH_RETRY_POLICY,
        timeout=PUBLISH_TIMEOUT_SECONDS,
        confirm_timeout=PUBLISH_TIMEOUT_SECONDS,
    )


def envelope_observation_id(kwargs: Mapping[str, Any] | None) -> str | None:
    """The observation id of a verify task's envelope, if it is a well-formed UUID."""
    envelope = (kwargs or {}).get("envelope")
    payload = envelope.get("payload") if isinstance(envelope, Mapping) else None
    value = payload.get("observation_id") if isinstance(payload, Mapping) else None
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def log_verify_failure(  # noqa: PLR0917 - Celery's Task.on_failure signature
    task: Any, exc: BaseException, task_id: str, args: Any, kwargs: Any, einfo: Any
) -> None:
    """``on_failure`` of the verify task: one log line, nothing else.

    Never touches the database, Redis or storage (see the module docstring);
    never logs the exception text (only its type).
    """
    logger.error(
        "verification_task_failed",
        task_id=task_id,
        observation_id=envelope_observation_id(kwargs),
        error_type=type(exc).__name__,
    )


@async_task(
    VERIFY_TASK_NAME,
    ignore_result=True,
    max_retries=_settings.verification.max_attempts,
    soft_time_limit=_settings.broker.task_soft_time_limit_seconds,
    time_limit=_settings.broker.task_time_limit_seconds,
    on_failure=log_verify_failure,
)
async def verify_observation(envelope: dict[str, Any]) -> None:
    """Run one verification attempt for the observation of ``envelope``."""
    await handle_observation_submitted(envelope)


def stop_after(budget_seconds: float) -> float:
    """Seconds after which a run with ``budget_seconds`` starts no new work."""
    if budget_seconds > 2 * RECONCILE_STOP_MARGIN_SECONDS:
        return budget_seconds - RECONCILE_STOP_MARGIN_SECONDS
    return budget_seconds / 2


async def reconcile_run(*, budget_seconds: float | None = None) -> dict[str, int]:
    """One reconcile run over the process' database; returns its counts.

    With ``budget_seconds`` the run starts no new work after
    :func:`stop_after` seconds (the rest is left to the next tick).
    """
    deadline = None if budget_seconds is None else time.monotonic() + stop_after(budget_seconds)
    report = await reconcile_verifications(
        db.sessionmaker, settings=get_settings(), send_task=send_verify_task, deadline=deadline
    )
    counts = report.as_dict()
    if any(counts.values()):
        logger.info("verification_reconcile_completed", **counts)
    return counts


@celery_app.task(name=RECONCILE_TASK_NAME, bind=True, ignore_result=True)
def reconcile(self: Any) -> dict[str, int]:
    """Recover stuck observations and misplaced photos; never raises (see the docstring)."""
    budget = coroutine_budget(self)
    try:
        counts: dict[str, int] = run_async(reconcile_run(budget_seconds=budget), timeout=budget)
    except Exception as exc:
        logger.warning("verification_reconcile_run_failed", error_type=type(exc).__name__)
        return ReconcileReport(failures=1).as_dict()
    return counts


@worker_init.connect
def load_verification_dependencies(**_: Any) -> None:
    """Load the verification adapters at worker start-up; stop the worker if they are invalid."""
    try:
        default_deps()
    except PluginLoadError as exc:
        logger.critical(
            "verification_dependencies_invalid",
            error=str(exc),
            consequence="the worker does not start",
        )
        raise SystemExit(1) from exc
