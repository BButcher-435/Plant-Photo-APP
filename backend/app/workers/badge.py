"""Badge award task.

``circuif.badges.award`` (queue ``badges``) is the ``badges`` consumer of
``observation.verified`` and ``contest.finalized``: the outbox relay sends it
``kwargs={"envelope": ...}`` and its body runs
:func:`app.modules.badges.consumers.handle`, which evaluates the badge rules
and awards what the event earns, records ``badge.awarded`` for every new
award and kicks the outbox relay after the commit. A transient outage makes
the handler raise ``RetryRequested`` and the task retries itself with the
same envelope after ``outbox.retry_base_seconds`` (``max_retries =
outbox.max_attempts``); an envelope it cannot handle is rejected without
requeue (dead-lettered). The handler is idempotent by event id, so
redeliveries are harmless.

Worker start-up (``worker_init``, before the pool forks) builds the badge
rule registry once (:func:`~app.modules.badges.rules.default_rule_registry`;
pool children inherit it): a rule plugin in ``badges.rule_plugins`` that
cannot be loaded stops the worker at start-up instead of failing every
event later.
"""

from __future__ import annotations

from typing import Any

import structlog
from celery.signals import worker_init

from app.core.config import get_settings
from app.core.plugins import PluginLoadError
from app.modules.badges.consumers import handle
from app.modules.badges.rules import default_rule_registry
from app.workers.celery_app import BADGES_TASK_NAME
from app.workers.runtime import async_task

__all__ = ["award_badges", "load_badge_rules"]

logger = structlog.get_logger(__name__)

_settings = get_settings()


@async_task(BADGES_TASK_NAME, ignore_result=True, max_retries=_settings.outbox.max_attempts)
async def award_badges(envelope: dict[str, Any]) -> None:
    """Award the badges one event earns."""
    await handle(envelope)


@worker_init.connect
def load_badge_rules(**_: Any) -> None:
    """Build the badge rule registry at worker start-up; stop the worker if a plugin is invalid."""
    try:
        default_rule_registry()
    except PluginLoadError as exc:
        logger.critical(
            "badge_rule_plugins_invalid",
            error=str(exc),
            consequence="the worker does not start",
        )
        raise SystemExit(1) from exc
