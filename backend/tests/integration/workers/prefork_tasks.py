"""Misbehaving tasks for the prefork reliability tests.

Only the worker subprocess started by ``test_prefork_reliability.py`` loads
this module (``celery worker --include``); it is not a test module and the
pytest process must not import it (see ``helpers.PREFORK_TASKS_MODULE``). Each task
counts its executions in Redis under a key chosen by the test, so the test
can tell how often the broker delivered the message.
"""

from __future__ import annotations

import os
import time

import redis
from celery.exceptions import SoftTimeLimitExceeded

from app.core.config import get_settings
from app.workers.celery_app import celery_app
from tests.integration.workers.helpers import EXIT_TASK_NAME, HANG_TASK_NAME

# Far beyond any hard time limit the tests configure.
_HANG_SECONDS = 120
# The pool usually notices a dead child at once, but that notification can be
# missed; the pool's periodic maintenance (every 5 s) then reports the
# WorkerLostError. Under the worker's 2 s hard limit the timeout could fire
# first and report TimeLimitExceeded (no retry), so this task keeps limits
# above the maintenance interval, as production's 60 s / 90 s are.
_EXIT_SOFT_TIME_LIMIT_SECONDS = 10
_EXIT_TIME_LIMIT_SECONDS = 15


def _count_execution(counter_key: str) -> None:
    client = redis.Redis.from_url(get_settings().redis.url)
    try:
        pipe = client.pipeline(transaction=True)
        pipe.incr(counter_key)
        pipe.expire(counter_key, 600)
        pipe.execute()
    finally:
        client.close()


@celery_app.task(name=HANG_TASK_NAME)
def hang_past_hard_limit(counter_key: str) -> None:
    _count_execution(counter_key)
    try:
        time.sleep(_HANG_SECONDS)
    except SoftTimeLimitExceeded:
        # Like a broad ``except Exception`` around a stuck external call: the
        # soft limit is swallowed, so only the hard limit can stop the task.
        time.sleep(_HANG_SECONDS)


@celery_app.task(
    name=EXIT_TASK_NAME,
    max_retries=1,
    default_retry_delay=0,
    soft_time_limit=_EXIT_SOFT_TIME_LIMIT_SECONDS,
    time_limit=_EXIT_TIME_LIMIT_SECONDS,
)
def exit_worker_process(counter_key: str) -> None:
    _count_execution(counter_key)
    # The pool child dies mid-task (as on an OOM kill or a segfault): the
    # parent reports WorkerLostError for the message.
    os._exit(1)
