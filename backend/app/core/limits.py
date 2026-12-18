"""Per-user and per-client write limiters configured by :class:`~app.core.config.RateLimitRule`.

Every Phase 4 write endpoint checks its limiter before any database or
storage work (:func:`enforce_user_limit`); over the limit the answer is 429
``rate_limited`` with ``Retry-After``. A limiter is a
:class:`~app.core.redis.SlidingWindowRateLimiter` on the process-wide Redis,
named after the endpoint group (``social-post``, ``dm-send``, ...) and keyed
by ``user:<uuid>`` (or a client key for limits applied before
authentication).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Final

import structlog

from app.core.config import RateLimitRule
from app.core.errors import RateLimitedError
from app.core.redis import (
    SlidingWindow,
    SlidingWindowRateLimiter,
    hit_sliding_windows,
    redis_manager,
)

__all__ = [
    "USER_KEY_PREFIX",
    "enforce_limit",
    "enforce_user_limit",
    "enforce_user_limits",
    "user_limit_key",
]

logger = structlog.get_logger(__name__)

USER_KEY_PREFIX: Final = "user:"


def user_limit_key(user_id: uuid.UUID) -> str:
    """The identifier a per-user limiter counts ``user_id`` under."""
    return f"{USER_KEY_PREFIX}{user_id}"


async def enforce_limit(name: str, rule: RateLimitRule, key: str) -> None:
    """Count one request of ``key`` against the limiter ``name``; 429 over ``rule``."""
    limiter = SlidingWindowRateLimiter(
        redis_manager.client,
        key_prefix=redis_manager.key_prefix,
        name=name,
        limit=rule.limit,
        window_seconds=rule.window_seconds,
    )
    result = await limiter.hit(key)
    if not result.allowed:
        logger.info("rate_limited", limiter=name)
        raise RateLimitedError(result.retry_after_seconds)


async def enforce_user_limit(name: str, rule: RateLimitRule, user_id: uuid.UUID) -> None:
    """:func:`enforce_limit` keyed by ``user:<user_id>``."""
    await enforce_limit(name, rule, user_limit_key(user_id))


async def enforce_user_limits(
    limits: Sequence[tuple[str, RateLimitRule]], user_id: uuid.UUID
) -> None:
    """:func:`enforce_user_limit` for each ``(name, rule)`` in order, in one Redis round trip.

    The first limiter over its rule answers 429 (its ``Retry-After``); the
    limiters after it are neither checked nor charged, like consecutive calls.
    """
    result = await hit_sliding_windows(
        redis_manager.client,
        key_prefix=redis_manager.key_prefix,
        windows=[
            SlidingWindow(name=name, limit=rule.limit, window_seconds=rule.window_seconds)
            for name, rule in limits
        ],
        identifier=user_limit_key(user_id),
    )
    if result.refused is not None:
        logger.info("rate_limited", limiter=result.refused.name)
        raise RateLimitedError(result.retry_after_seconds)
