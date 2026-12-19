"""Feed fan-out task.

``circuif.fanout.feed`` (queue ``fanout``) is the ``feed`` consumer of
``observation.verified``, ``observation.deleted``,
``observation.verification_revoked``, ``observation.visibility_changed``,
``post.state_changed``, ``follow.created`` and ``follow.accepted``: the outbox
relay sends it ``kwargs={"envelope": ...}`` and its body runs
:func:`app.modules.feed.consumers.handle`, which shares a verified public or
followers-only observation as a post, writes posts to the Redis timelines
(revision-guarded) and pushes them to the followers' existing home timelines
(celebrities are pulled at read time instead), retracts held, removed or
privately observed posts, tombstones and removes the posts of deleted or
revoked content, and backfills the home timeline of a new follower. A
transient outage (database or Redis) makes the handler raise
``RetryRequested`` and the task retries itself with the same envelope after
``outbox.retry_base_seconds`` (``max_retries = outbox.max_attempts``); an
envelope it cannot handle is rejected without requeue (dead-lettered). The
handler is idempotent by event id and claims the event only after its Redis
writes, so redeliveries are harmless.
"""

from __future__ import annotations

from typing import Any

from app.core.config import get_settings
from app.modules.feed.consumers import handle
from app.workers.celery_app import FEED_TASK_NAME
from app.workers.runtime import async_task

__all__ = ["fanout_feed"]

_settings = get_settings()


@async_task(FEED_TASK_NAME, ignore_result=True, max_retries=_settings.outbox.max_attempts)
async def fanout_feed(envelope: dict[str, Any]) -> None:
    """Apply one observation, post or follow event to the feed (posts, metadata, timelines)."""
    await handle(envelope)
