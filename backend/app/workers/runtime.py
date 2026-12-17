"""Async runtime of the Celery workers: one event loop per worker process.

Domain logic is ``async`` (SQLAlchemy asyncio, redis.asyncio, aioboto3), Celery
task bodies are synchronous. This module bridges the two:

* :func:`run_async` runs a coroutine to completion on the process' event loop.
  The loop and the process-wide resources initialised in it (``db`` with a
  small pool, ``redis_manager``, ``object_storage``) are created lazily on
  first use, or eagerly in prefork pool children (``worker_process_init``),
  and disposed at process shutdown. asyncpg connections, the Redis pool and
  the S3 clients are bound to that loop, so they are reused by every task the
  process runs.
* :func:`async_task` turns ``async def handler(**kwargs)`` into a Celery task
  whose body is ``run_async(handler(**kwargs))``. The handler stays a plain
  coroutine function (tests ``await handler(envelope=...)`` without Celery)
  and never imports Celery: it raises :class:`RetryRequested` or
  :class:`PermanentTaskError`, which the task body maps to ``self.retry`` and
  ``Reject(requeue=False)`` (dead-lettering).

Supported pools: ``prefork`` (default) and ``solo``. Tasks then always run on
the main thread of their process. The ``threads``, ``gevent`` and
``eventlet`` pools run tasks concurrently on other threads or greenlets of
one process, which one event loop cannot serve: :func:`run_async` refuses to
run there (:class:`UnsupportedPoolError`) and the worker logs an error at
start-up.

Time limits: the coroutine runs under ``asyncio.timeout`` of the task's soft
limit minus :data:`SOFT_LIMIT_MARGIN_SECONDS`, so ``async with`` blocks and
``finally`` clauses run inside the loop (transactions roll back, connections
return to their pools) before :class:`SoftTimeLimitExceeded` is raised. If an
exception nevertheless escapes the loop (Celery's own soft-limit signal, say),
every pending task of the loop is cancelled and drained for at most
:data:`DRAIN_TIMEOUT_SECONDS`; if that fails, the resources are disposed,
the loop is closed and both are recreated on next use. A resource whose
close fails is forgotten without being closed, so the next use always
starts over instead of finding a half-disposed runtime.

Fork safety: the runtime records the pid that created it. In another pid (a
prefork child that inherited a parent's runtime) it first drops the inherited
holders without closing them (``reset_after_fork``: closing would act on
sockets the parent still uses), then initialises fresh ones.
"""

from __future__ import annotations

import asyncio
import functools
import os
import threading
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any, Final, Generic, ParamSpec, TypeVar

import structlog
from celery import Task
from celery.concurrency import get_implementation
from celery.exceptions import Reject, SoftTimeLimitExceeded
from celery.signals import (
    worker_init,
    worker_process_init,
    worker_process_shutdown,
    worker_shutdown,
)

from app.core.config import Settings, get_settings
from app.core.db import db
from app.core.redis import redis_manager
from app.core.storage import object_storage
from app.workers.base import CircuifTask
from app.workers.celery_app import celery_app

logger = structlog.get_logger(__name__)

P = ParamSpec("P")
R = TypeVar("R")

# Connections per worker process: a process runs one task at a time.
WORKER_DB_POOL_SIZE: Final = 2
WORKER_DB_MAX_OVERFLOW: Final = 2
WORKER_APPLICATION_NAME: Final = "circuif-worker"
# The coroutine budget is the soft time limit minus this margin, leaving time
# for cleanup before Celery's own soft-limit signal.
SOFT_LIMIT_MARGIN_SECONDS: Final = 5.0
# Upper bound for cancelled tasks to finish, and for disposing resources.
DRAIN_TIMEOUT_SECONDS: Final = 5.0
DISPOSE_TIMEOUT_SECONDS: Final = 10.0
SUPPORTED_POOLS: Final = frozenset({"prefork", "solo"})


class UnsupportedPoolError(RuntimeError):
    """``run_async`` was called off the main thread (threads/gevent/eventlet pool)."""


class RetryRequested(Exception):  # noqa: N818 - a request, not an error
    """Raised by a handler to have its task retried after ``countdown`` seconds.

    ``reason`` is stored in logs and broker messages and must already be
    safe: a fixed message (exception type name plus fixed text), redacted.
    """

    def __init__(self, countdown: float, reason: str) -> None:
        if countdown < 0:
            msg = "countdown must be >= 0"
            raise ValueError(msg)
        self.countdown = countdown
        self.reason = reason
        super().__init__(reason)


class PermanentTaskError(Exception):
    """Raised by a handler for input that can never succeed: rejected, not retried.

    The task rejects its message without requeue, so it is dead-lettered for
    inspection. ``reason`` must already be safe (see :class:`RetryRequested`).
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class TaskRetryError(Exception):
    """What a task records when it retries, or fails after its last retry.

    Carries only the handler's (already safe) reason, never the original
    exception or its arguments.
    """


@dataclass(slots=True)
class _Runtime:
    pid: int
    thread_id: int
    loop: asyncio.AbstractEventLoop


_runtime: _Runtime | None = None
# Inherited (forked) loops are never closed: their selector and self-pipe
# descriptors are shared with the parent. Keeping a reference also keeps
# their finalizers from running in the child.
_abandoned_loops: list[asyncio.AbstractEventLoop] = []


def _resources_initialised() -> bool:
    return db.is_initialized or redis_manager.is_initialized or object_storage.is_initialized


async def _init_resources(settings: Settings) -> None:
    database = settings.database.model_copy(
        update={"pool_size": WORKER_DB_POOL_SIZE, "max_overflow": WORKER_DB_MAX_OVERFLOW}
    )
    db.init(database, application_name=WORKER_APPLICATION_NAME)
    redis_manager.init(settings.redis)
    await object_storage.init(settings.storage)


async def _dispose_resources() -> None:
    # Each one independently: a failing close must not leak the others.
    for close in (db.dispose, redis_manager.close, object_storage.close):
        try:
            await close()
        except Exception as exc:
            logger.warning("worker_resource_close_failed", error_type=type(exc).__name__)


def _drop_resources() -> None:
    """Forget the holders without closing them (last resort, or after a fork)."""
    db.reset_after_fork()
    redis_manager.reset_after_fork()
    object_storage.reset_after_fork()


def _dispose_in(loop: asyncio.AbstractEventLoop, timeout_seconds: float) -> None:
    """Dispose the resources on ``loop``, then forget every holder still set.

    A holder only forgets its client once the client closed: one whose close
    raised (:func:`_dispose_resources` logs and goes on), or that did not
    finish within ``timeout_seconds``, would otherwise stay initialised, and
    every later :func:`run_async` in this process would refuse to create a
    new runtime. Dropping a holder that was closed is a no-op. Never raises
    (the original error of the caller is the one to report).
    """
    try:
        loop.run_until_complete(asyncio.wait_for(_dispose_resources(), timeout_seconds))
    except BaseException as exc:
        logger.warning("worker_runtime_dispose_failed", error_type=type(exc).__name__)
    finally:
        _drop_resources()


def _abandon(runtime: _Runtime) -> None:
    _drop_resources()
    _abandoned_loops.append(runtime.loop)


def _on_main_thread() -> bool:
    return threading.current_thread() is threading.main_thread()


def _unsupported_pool_error() -> UnsupportedPoolError:
    return UnsupportedPoolError(
        "the async worker runtime needs the prefork or solo pool: tasks must run on the "
        "main thread of their process (threads, gevent and eventlet pools are unsupported)"
    )


def _current_runtime(settings: Settings | None = None) -> _Runtime:
    """The runtime of this process and thread, created on first use."""
    global _runtime  # noqa: PLW0603 - one runtime per process
    runtime = _runtime
    if runtime is not None and runtime.pid != os.getpid():
        _abandon(runtime)
        runtime = _runtime = None
    if runtime is not None:
        if runtime.thread_id != threading.get_ident():
            raise _unsupported_pool_error()
        return runtime
    if not _on_main_thread():
        raise _unsupported_pool_error()
    if _resources_initialised():
        msg = (
            "db, redis_manager or object_storage is already initialised outside the worker "
            "runtime in this process; the runtime must own them"
        )
        raise RuntimeError(msg)
    loop = asyncio.new_event_loop()
    runtime = _Runtime(os.getpid(), threading.get_ident(), loop)
    try:
        loop.run_until_complete(_init_resources(settings or get_settings()))
    except BaseException:
        try:
            _dispose_in(loop, DISPOSE_TIMEOUT_SECONDS)
        finally:
            loop.close()
        raise
    _runtime = runtime
    return runtime


def init_runtime(settings: Settings | None = None) -> None:
    """Create the loop and resources of this process now (idempotent)."""
    _current_runtime(settings)


def shutdown_runtime() -> None:
    """Dispose the resources and close the loop of this process (idempotent).

    A runtime inherited from a parent process is only dropped, never closed.
    Calls from a thread other than the runtime's are ignored.
    """
    global _runtime  # noqa: PLW0603 - one runtime per process
    runtime = _runtime
    if runtime is None:
        return
    if runtime.pid != os.getpid():
        _abandon(runtime)
        _runtime = None
        return
    if runtime.thread_id != threading.get_ident():
        logger.warning("worker_runtime_shutdown_skipped", reason="called from another thread")
        return
    _runtime = None
    try:
        _dispose_in(runtime.loop, DISPOSE_TIMEOUT_SECONDS)
    finally:
        runtime.loop.close()


def _drain(loop: asyncio.AbstractEventLoop) -> bool:
    """Cancel every pending task of ``loop`` and wait for them; True if all finished."""
    pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
    if not pending:
        return True
    for task in pending:
        task.cancel()
    try:
        loop.run_until_complete(asyncio.wait(pending, timeout=DRAIN_TIMEOUT_SECONDS))
    except BaseException as exc:
        logger.warning("worker_runtime_drain_failed", error_type=type(exc).__name__)
        return False
    for task in pending:
        # Mark the outcome as retrieved: no "exception was never retrieved" noise.
        if task.done() and not task.cancelled():
            task.exception()
    return all(task.done() for task in pending)


def _reset_after_failure(runtime: _Runtime) -> None:
    """Last resort: dispose (or drop) the resources and close the loop."""
    global _runtime  # noqa: PLW0603 - one runtime per process
    _runtime = None
    try:
        _dispose_in(runtime.loop, DRAIN_TIMEOUT_SECONDS)
    finally:
        runtime.loop.close()
    logger.warning("worker_runtime_reset", reason="pending tasks did not finish")


async def _bounded(coro: Coroutine[Any, Any, R], budget_seconds: float | None) -> R:
    if budget_seconds is None:
        return await coro
    deadline = asyncio.timeout(budget_seconds)
    try:
        async with deadline:
            return await coro
    except TimeoutError:
        if deadline.expired():
            msg = f"the task exceeded its time budget of {budget_seconds:g} s"
            raise SoftTimeLimitExceeded(msg) from None
        raise


def run_async(coro: Coroutine[Any, Any, R], *, timeout: float | None = None) -> R:
    """Run ``coro`` to completion on this process' event loop.

    ``timeout`` (seconds) bounds it inside the loop; when it expires the
    coroutine is cancelled (its cleanup runs) and
    :class:`~celery.exceptions.SoftTimeLimitExceeded` is raised. Must be
    called from the main thread, outside any running event loop.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        coro.close()
        msg = "run_async() cannot be called from a running event loop; await the coroutine"
        raise RuntimeError(msg)
    try:
        runtime = _current_runtime()
    except BaseException:
        coro.close()
        raise
    loop = runtime.loop
    main = loop.create_task(_bounded(coro, timeout))
    try:
        return loop.run_until_complete(main)
    except BaseException:
        if not _drain(loop):
            _reset_after_failure(runtime)
        raise


def coroutine_budget(task: Task[Any, Any]) -> float | None:
    """Soft time limit of the running task minus the cleanup margin.

    Limits stamped on the message win over the task's and the app's (that is
    what the pool enforces). For soft limits of at most twice the margin, half
    the limit is used instead.
    """
    stamped = task.request.timelimit or (None, None)
    soft = stamped[1] or task.soft_time_limit or task.app.conf.task_soft_time_limit
    if not soft:
        return None
    soft = float(soft)
    if soft > 2 * SOFT_LIMIT_MARGIN_SECONDS:
        return soft - SOFT_LIMIT_MARGIN_SECONDS
    return soft / 2


class AsyncTask(Generic[P, R]):
    """A coroutine function registered as a Celery task.

    Calling it returns the coroutine (``await handler(envelope=...)``);
    ``.task`` is the Celery task (``handler.task.apply_async(...)``).
    """

    def __init__(self, function: Callable[P, Coroutine[Any, Any, R]], task: Any) -> None:
        self._function = function
        self.task: Any = task
        functools.update_wrapper(self, function)

    @property
    def name(self) -> str:
        return str(self.task.name)

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> Coroutine[Any, Any, R]:
        return self._function(*args, **kwargs)


def async_task(
    name: str, **celery_options: Any
) -> Callable[[Callable[P, Coroutine[Any, Any, R]]], AsyncTask[P, R]]:
    """Register ``async def handler(**kwargs)`` as the Celery task ``name``.

    The task is bound, uses :class:`~app.workers.base.CircuifTask` and takes
    keyword arguments only. Its body runs the handler with :func:`run_async`
    under the soft-limit budget and maps :class:`RetryRequested` to
    ``self.retry(countdown=..., kwargs=..., max_retries=self.max_retries)``
    and :class:`PermanentTaskError` to ``Reject(requeue=False)``.
    """

    def decorator(function: Callable[P, Coroutine[Any, Any, R]]) -> AsyncTask[P, R]:
        handler: Callable[..., Coroutine[Any, Any, R]] = function

        def run(self: Task[Any, Any], **kwargs: Any) -> R:
            try:
                return run_async(handler(**kwargs), timeout=coroutine_budget(self))
            except RetryRequested as request:
                raise self.retry(
                    countdown=request.countdown,
                    kwargs=kwargs,
                    max_retries=self.max_retries,
                    exc=TaskRetryError(request.reason),
                ) from None
            except PermanentTaskError as error:
                logger.warning("task_rejected", reason=error.reason)
                raise Reject(error.reason, requeue=False) from None

        run.__name__ = function.__name__
        run.__qualname__ = function.__qualname__
        run.__module__ = function.__module__
        run.__doc__ = function.__doc__
        register: Any = celery_app.task(name=name, bind=True, base=CircuifTask, **celery_options)
        return AsyncTask(function, register(run))

    return decorator


def _pool_name(pool_cls: Any) -> str:
    implementation = get_implementation(pool_cls)
    module = getattr(implementation, "__module__", "")
    return module.rsplit(".", 1)[-1] if module.startswith("celery.concurrency.") else module


@worker_init.connect
def _check_worker_pool(sender: Any = None, **_: Any) -> None:
    # Only logs: the async tasks themselves refuse to run on such a pool.
    configured = getattr(sender, "pool_cls", None) or "prefork"
    pool = _pool_name(configured)
    if pool not in SUPPORTED_POOLS:
        logger.error(
            "async_runtime_unsupported_pool",
            pool=configured if isinstance(configured, str) else pool,
            supported=sorted(SUPPORTED_POOLS),
            consequence="async tasks fail with UnsupportedPoolError",
        )


@worker_process_init.connect
def _init_pool_process(**_: Any) -> None:
    # Prefork children: create the loop and resources before the first task.
    try:
        init_runtime()
    except Exception as exc:
        # The first task retries the initialisation (and reports a failure).
        logger.warning("worker_runtime_init_failed", error_type=type(exc).__name__)


@worker_process_shutdown.connect
def _shutdown_pool_process(**_: Any) -> None:
    shutdown_runtime()


@worker_shutdown.connect
def _shutdown_worker(**_: Any) -> None:
    # The solo pool runs tasks in the worker's main process.
    shutdown_runtime()
