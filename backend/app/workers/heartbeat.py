"""Worker heartbeat.

Celery beat schedules :func:`heartbeat` every
``broker.heartbeat_interval_seconds`` on the dedicated ``heartbeat`` queue,
which every worker consumes and which holds at most one message, dropped
(never dead-lettered) after one interval. The worker that executes it records
``{hostname: ISO-8601 UTC time}`` in a Redis hash, so a fresh entry proves the
whole chain beat -> RabbitMQ -> worker -> Redis is alive. The API readiness
probe reports the chain as stale when the newest entry is older than
``HEARTBEAT_STALE_FACTOR`` intervals.
"""

from __future__ import annotations

import math
import socket
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

import redis

from app.core.config import Settings, get_settings
from app.core.redis import build_key
from app.workers.celery_app import HEARTBEAT_TASK_NAME, celery_app

HEARTBEAT_STALE_FACTOR = 3


def heartbeat_key(key_prefix: str) -> str:
    return build_key(key_prefix, "workers", "heartbeat")


def heartbeat_max_age(settings: Settings) -> timedelta:
    return timedelta(seconds=settings.broker.heartbeat_interval_seconds * HEARTBEAT_STALE_FACTOR)


def _as_text(value: bytes | str) -> str:
    return value.decode(errors="replace") if isinstance(value, bytes) else value


def parse_heartbeats(raw: Mapping[bytes | str, bytes | str]) -> dict[str, datetime]:
    """Decode the heartbeat hash ``{hostname: timestamp}``, skipping malformed entries."""
    beats: dict[str, datetime] = {}
    for field, value in raw.items():
        try:
            beat = datetime.fromisoformat(_as_text(value))
        except ValueError:
            continue
        if beat.tzinfo is not None:
            beats[_as_text(field)] = beat
    return beats


@lru_cache(maxsize=1)
def _redis_client(url: str, socket_timeout: float) -> redis.Redis:
    # Created lazily inside the worker (child) process, never before a fork.
    return redis.Redis.from_url(
        url, socket_timeout=socket_timeout, socket_connect_timeout=socket_timeout
    )


@celery_app.task(name=HEARTBEAT_TASK_NAME, bind=True, ignore_result=True)
def heartbeat(self: Any) -> None:
    settings = get_settings()
    now = datetime.now(UTC)
    hostname: str = self.request.hostname or socket.gethostname()
    client = _redis_client(settings.redis.url, settings.redis.socket_timeout_seconds)
    key = heartbeat_key(settings.redis.key_prefix)
    max_age = heartbeat_max_age(settings)

    # Drop entries of workers that stopped beating (e.g. replaced containers
    # with new hostnames) so the hash does not grow without bound.
    raw = client.hgetall(key)
    keep = {name for name, beat in parse_heartbeats(raw).items() if now - beat <= max_age}
    keep.add(hostname)
    stale = [field for field in raw if _as_text(field) not in keep]

    pipe = client.pipeline(transaction=True)
    pipe.hset(key, hostname, now.isoformat())
    if stale:
        pipe.hdel(key, *stale)
    # The whole hash disappears once every worker has been silent long enough.
    pipe.expire(key, math.ceil(max_age.total_seconds()))
    pipe.execute()
