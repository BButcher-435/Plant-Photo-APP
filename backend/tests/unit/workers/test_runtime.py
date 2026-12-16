"""The async worker runtime: one event loop per process, budgets, fork safety.

Initialising the runtime only creates clients (the database engine, the
Redis pool and the S3 clients connect lazily), so these tests need no
backing service. Database-backed behaviour (connections returned after a
soft time limit, a forked child leaving the parent's connections open) is
covered by ``tests/integration/workers/test_runtime.py``.
"""

from __future__ import annotations

import asyncio
import os
import signal
import threading
from collections.abc import Iterator
from types import FrameType, SimpleNamespace
from typing import Any

import pytest
from celery.exceptions import Reject, Retry, SoftTimeLimitExceeded

from app.core.config import get_settings
from app.core.db import db
from app.core.redis import redis_manager
from app.core.storage import object_storage
from app.workers import runtime
from app.workers.base import CircuifTask
from app.workers.celery_app import celery_app
from app.workers.runtime import (
    SOFT_LIMIT_MARGIN_SECONDS,
    PermanentTaskError,
    RetryRequested,
    TaskRetryError,
    UnsupportedPoolError,
    async_task,
    coroutine_budget,
    init_runtime,
    run_async,
    shutdown_runtime,
)
from tests.logs import capture_module_logs


@async_task("circuif.tests.runtime_double", max_retries=3, ignore_result=True)
async def double(*, value: int) -> int:
    """Return twice ``value`` (proves the handler stays a plain coroutine function)."""
    await asyncio.sleep(0)
    return value * 2


@async_task("circuif.tests.runtime_retry", max_retries=4)
async def ask_for_retry(*, value: int) -> int:
    raise RetryRequested(countdown=7.5, reason="ClassifierUnavailableError: unavailable")


@async_task("circuif.tests.runtime_permanent")
async def refuse(*, value: int) -> int:
    raise PermanentTaskError("unknown event type 'thing.happened'")


def _holders_initialised() -> bool:
    return db.is_initialized or redis_manager.is_initialized or object_storage.is_initialized


def _current_loop() -> asyncio.AbstractEventLoop:
    assert runtime._runtime is not None
    return runtime._runtime.loop


@pytest.fixture(autouse=True)
def clean_runtime() -> Iterator[None]:
    """Every test starts without a runtime and leaves none behind."""
    assert runtime._runtime is None
    assert not _holders_initialised()
    yield
    shutdown_runtime()
    assert runtime._runtime is None
    assert not _holders_initialised()


@pytest.fixture
def soft_limit_signal() -> Iterator[None]:
    """Make SIGUSR1 raise ``SoftTimeLimitExceeded`` like billiard's pool child does."""

    def raise_soft_limit(signum: int, frame: FrameType | None) -> None:
        raise SoftTimeLimitExceeded

    previous = signal.signal(signal.SIGUSR1, raise_soft_limit)
    try:
        yield
    finally:
        signal.signal(signal.SIGUSR1, previous)


def _signal_when(started: threading.Event) -> threading.Thread:
    """Send SIGUSR1 to this process once ``started`` is set (from another thread)."""

    def fire() -> None:
        if started.wait(10):
            os.kill(os.getpid(), signal.SIGUSR1)

    thread = threading.Thread(target=fire, daemon=True)
    thread.start()
    return thread


# --- run_async ----------------------------------------------------------------


def test_run_async_reuses_one_loop_and_initialises_the_resources_once() -> None:
    assert run_async(double(value=2)) == 4
    loop = _current_loop()
    engine = db.engine
    client = redis_manager.client
    s3 = object_storage.client

    assert run_async(double(value=5)) == 10
    assert _current_loop() is loop
    assert db.engine is engine
    assert redis_manager.client is client
    assert object_storage.client is s3
    # A process runs one task at a time: a small pool is enough.
    assert db.engine.pool.size() == runtime.WORKER_DB_POOL_SIZE


def test_init_runtime_is_idempotent_and_shutdown_closes_the_loop() -> None:
    init_runtime()
    loop = _current_loop()
    init_runtime()

    assert _current_loop() is loop
    shutdown_runtime()
    assert loop.is_closed()
    assert not _holders_initialised()
    # A second shutdown is harmless; a later task starts a fresh runtime.
    shutdown_runtime()
    assert run_async(double(value=1)) == 2
    assert _current_loop() is not loop


async def test_run_async_refuses_to_run_inside_a_running_loop() -> None:
    coroutine = double(value=1)

    with pytest.raises(RuntimeError, match="running event loop"):
        run_async(coroutine)
    # The coroutine was closed, not leaked as "never awaited".
    assert coroutine.cr_frame is None


@pytest.mark.parametrize("initialised_first", [False, True])
def test_run_async_refuses_other_threads(initialised_first: bool) -> None:
    if initialised_first:
        init_runtime()
    errors: list[BaseException] = []

    def call() -> None:
        try:
            run_async(double(value=1))
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=call)
    thread.start()
    thread.join()

    (error,) = errors
    assert isinstance(error, UnsupportedPoolError)
    assert "prefork or solo" in str(error)


def test_resources_initialised_elsewhere_are_not_taken_over() -> None:
    db.init(get_settings().database)
    try:
        with pytest.raises(RuntimeError, match="must own them"):
            run_async(double(value=1))
    finally:
        # A private loop: asyncio.run would also reset the main thread's loop policy.
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(db.dispose())
        finally:
            loop.close()


def test_a_failing_initialisation_leaves_nothing_behind(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken_storage_init(settings: Any) -> None:
        raise OSError("storage endpoint misconfigured")

    monkeypatch.setattr(object_storage, "init", broken_storage_init)

    with pytest.raises(OSError, match="misconfigured"):
        run_async(double(value=1))
    assert runtime._runtime is None
    assert not _holders_initialised()


# --- Time budgets ----------------------------------------------------------------


def test_the_budget_cancels_the_coroutine_and_runs_its_cleanup() -> None:
    cleaned_up: list[str] = []

    async def slow() -> None:
        try:
            await asyncio.sleep(30)
        finally:
            cleaned_up.append("finally")

    with pytest.raises(SoftTimeLimitExceeded, match="time budget"):
        run_async(slow(), timeout=0.05)

    assert cleaned_up == ["finally"]
    assert not asyncio.all_tasks(_current_loop())
    # The loop stays usable.
    assert run_async(double(value=3)) == 6


def test_a_timeout_raised_by_the_coroutine_itself_is_not_a_budget_overrun() -> None:
    async def own_timeout() -> None:
        async with asyncio.timeout(0.01):
            await asyncio.sleep(1)

    with pytest.raises(TimeoutError):
        run_async(own_timeout(), timeout=30)


@pytest.mark.usefixtures("soft_limit_signal")
def test_a_soft_limit_signal_cancels_every_pending_task() -> None:
    started = threading.Event()
    cleaned_up: list[str] = []

    async def child() -> None:
        try:
            await asyncio.sleep(30)
        finally:
            cleaned_up.append("child")

    async def busy() -> None:
        task = asyncio.create_task(child())
        try:
            await asyncio.sleep(0)
            started.set()
            await asyncio.sleep(30)
        finally:
            cleaned_up.append("main")
            # The signal may also interrupt this frame itself (then nothing
            # else cancels the child).
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    run_async(double(value=1))
    loop = _current_loop()
    _signal_when(started)

    with pytest.raises(SoftTimeLimitExceeded):
        run_async(busy())

    assert sorted(cleaned_up) == ["child", "main"]
    assert not asyncio.all_tasks(loop)
    # Draining succeeded: the same loop and resources serve the next task.
    assert _current_loop() is loop
    assert run_async(double(value=4)) == 8


@pytest.mark.usefixtures("soft_limit_signal")
def test_tasks_that_ignore_cancellation_make_the_runtime_start_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime, "DRAIN_TIMEOUT_SECONDS", 0.1)
    started = threading.Event()

    async def stubborn(entered: asyncio.Event) -> None:
        while True:
            try:
                entered.set()
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                continue

    async def busy() -> None:
        entered = asyncio.Event()
        asyncio.create_task(stubborn(entered))  # noqa: RUF006 - deliberately unreachable
        # Only a task that already runs can ignore its cancellation.
        await entered.wait()
        started.set()
        await asyncio.sleep(30)

    run_async(double(value=1))
    loop = _current_loop()
    engine = db.engine
    _signal_when(started)

    with pytest.raises(SoftTimeLimitExceeded):
        run_async(busy())

    # The loop was closed and the resources disposed; the next task starts over.
    assert runtime._runtime is None
    assert loop.is_closed()
    assert not _holders_initialised()
    assert run_async(double(value=2)) == 4
    assert _current_loop() is not loop
    assert db.engine is not engine


def _close_fails_once(monkeypatch: pytest.MonkeyPatch, holder: Any, method: str) -> list[str]:
    """Make ``holder.<method>()`` raise on its first call; returns the calls made."""
    calls: list[str] = []
    real = getattr(holder, method)

    async def failing_once() -> None:
        calls.append(method)
        if len(calls) == 1:
            raise ConnectionError("close failed")
        await real()

    monkeypatch.setattr(holder, method, failing_once)
    return calls


def _forget_abandoned() -> None:
    db._abandoned.clear()
    db._abandoned_pools.clear()
    redis_manager._abandoned.clear()
    object_storage._abandoned.clear()


@pytest.mark.usefixtures("soft_limit_signal")
def test_a_failing_close_during_a_reset_does_not_wedge_the_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime, "DRAIN_TIMEOUT_SECONDS", 0.1)
    started = threading.Event()

    async def stubborn(entered: asyncio.Event) -> None:
        while True:
            try:
                entered.set()
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                continue

    async def busy() -> None:
        entered = asyncio.Event()
        asyncio.create_task(stubborn(entered))  # noqa: RUF006 - deliberately unreachable
        await entered.wait()
        started.set()
        await asyncio.sleep(30)

    run_async(double(value=1))
    client = redis_manager.client
    calls = _close_fails_once(monkeypatch, redis_manager, "close")
    _signal_when(started)

    try:
        with capture_module_logs(runtime) as logs, pytest.raises(SoftTimeLimitExceeded):
            run_async(busy())

        assert calls == ["close"]
        assert "worker_resource_close_failed" in [log["event"] for log in logs]
        # The holder whose close failed was forgotten too: the next task
        # starts over instead of refusing to run in this process.
        assert not _holders_initialised()
        assert run_async(double(value=3)) == 6
        assert redis_manager.client is not client
    finally:
        shutdown_runtime()
        _forget_abandoned()


def test_a_failing_close_at_shutdown_leaves_no_holder_behind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_async(double(value=1))
    engine = db.engine
    _close_fails_once(monkeypatch, db, "dispose")

    try:
        shutdown_runtime()

        assert runtime._runtime is None
        assert not _holders_initialised()
        assert run_async(double(value=2)) == 4
        assert db.engine is not engine
    finally:
        shutdown_runtime()
        _forget_abandoned()


def test_a_failing_close_after_a_failed_initialisation_leaves_no_holder_behind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_init = object_storage.init

    async def broken_storage_init(settings: Any) -> None:
        raise OSError("storage endpoint misconfigured")

    monkeypatch.setattr(object_storage, "init", broken_storage_init)
    _close_fails_once(monkeypatch, redis_manager, "close")

    try:
        # The initialisation error is reported, not the close error.
        with pytest.raises(OSError, match="misconfigured"):
            run_async(double(value=1))

        assert runtime._runtime is None
        assert not _holders_initialised()
        monkeypatch.setattr(object_storage, "init", real_init)
        assert run_async(double(value=2)) == 4
    finally:
        shutdown_runtime()
        _forget_abandoned()


@pytest.mark.parametrize(
    ("stamped", "task_soft", "app_soft", "expected"),
    [
        ((90, 60), None, 30, 60 - SOFT_LIMIT_MARGIN_SECONDS),
        (None, 40, 30, 40 - SOFT_LIMIT_MARGIN_SECONDS),
        (None, None, 30, 30 - SOFT_LIMIT_MARGIN_SECONDS),
        ((90, None), None, 20, 20 - SOFT_LIMIT_MARGIN_SECONDS),
        (None, None, 8, 4.0),
        (None, None, None, None),
    ],
)
def test_coroutine_budget_is_the_soft_limit_minus_the_margin(
    stamped: tuple[int | None, int | None] | None,
    task_soft: int | None,
    app_soft: int | None,
    expected: float | None,
) -> None:
    task = SimpleNamespace(
        request=SimpleNamespace(timelimit=stamped),
        soft_time_limit=task_soft,
        app=SimpleNamespace(conf=SimpleNamespace(task_soft_time_limit=app_soft)),
    )

    assert coroutine_budget(task) == expected  # type: ignore[arg-type]


# --- Fork safety -----------------------------------------------------------------


def test_an_inherited_runtime_is_replaced_without_closing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_async(double(value=1))
    parent_loop = _current_loop()
    parent_engine = db.engine
    parent_redis = redis_manager.client
    parent_s3 = object_storage.client

    # Simulate a prefork child: same memory, another pid.
    monkeypatch.setattr(runtime.os, "getpid", lambda: os.getppid() + 100_000)
    try:
        assert run_async(double(value=2)) == 4

        assert _current_loop() is not parent_loop
        assert not parent_loop.is_closed()
        assert db.engine is not parent_engine
        assert redis_manager.client is not parent_redis
        assert object_storage.client is not parent_s3
        # The parent's holders stay referenced (no finalizer acts on shared sockets).
        assert parent_engine in db._abandoned
        assert parent_redis in redis_manager._abandoned
        assert parent_loop in runtime._abandoned_loops
    finally:
        shutdown_runtime()
        runtime._abandoned_loops.remove(parent_loop)
        parent_loop.close()
        db._abandoned.clear()
        redis_manager._abandoned.clear()
        object_storage._abandoned.clear()


def test_shutdown_in_a_child_only_drops_the_inherited_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_async(double(value=1))
    parent_loop = _current_loop()
    monkeypatch.setattr(runtime.os, "getpid", lambda: os.getppid() + 100_000)

    shutdown_runtime()

    assert runtime._runtime is None
    assert not parent_loop.is_closed()
    assert not _holders_initialised()
    runtime._abandoned_loops.remove(parent_loop)
    parent_loop.close()
    db._abandoned.clear()
    redis_manager._abandoned.clear()
    object_storage._abandoned.clear()


def test_shutdown_from_another_thread_is_ignored() -> None:
    init_runtime()
    loop = _current_loop()

    with capture_module_logs(runtime) as logs:
        thread = threading.Thread(target=shutdown_runtime)
        thread.start()
        thread.join()

    assert _current_loop() is loop
    assert not loop.is_closed()
    assert [log["event"] for log in logs] == ["worker_runtime_shutdown_skipped"]


# --- Worker signals ----------------------------------------------------------------


def test_pool_children_initialise_the_runtime_at_start() -> None:
    runtime._init_pool_process()
    loop = _current_loop()

    runtime._shutdown_pool_process()

    assert runtime._runtime is None
    assert loop.is_closed()


def test_a_failed_eager_initialisation_is_only_logged(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(settings: Any = None) -> None:
        raise OSError("database unreachable")

    monkeypatch.setattr(runtime, "init_runtime", broken)

    with capture_module_logs(runtime) as logs:
        runtime._init_pool_process()

    assert logs == [
        {
            "event": "worker_runtime_init_failed",
            "error_type": "OSError",
            "log_level": "warning",
        }
    ]


@pytest.mark.parametrize(
    ("pool", "supported"),
    [
        ("prefork", True),
        ("solo", True),
        ("threads", False),
        ("gevent", False),
        ("eventlet", False),
    ],
)
def test_unsupported_pools_are_reported_at_worker_start(pool: str, supported: bool) -> None:
    with capture_module_logs(runtime) as logs:
        runtime._check_worker_pool(sender=SimpleNamespace(pool_cls=pool))

    if supported:
        assert logs == []
    else:
        (log,) = logs
        assert log["event"] == "async_runtime_unsupported_pool"
        assert log["log_level"] == "error"
        assert log["pool"] == pool


# --- async_task ----------------------------------------------------------------


async def test_the_handler_stays_a_plain_coroutine_function() -> None:
    assert await double(value=21) == 42
    assert double.__name__ == "double"
    assert double.__doc__ is not None
    assert "plain coroutine function" in double.__doc__


def test_the_task_is_registered_bound_with_the_project_base_class() -> None:
    task = celery_app.tasks["circuif.tests.runtime_double"]

    # ``double.task`` is Celery's lazy proxy of the registered task.
    assert task is double.task._get_current_object()
    assert double.name == "circuif.tests.runtime_double"
    assert isinstance(task, CircuifTask)
    assert task.max_retries == 3
    assert task.ignore_result is True
    # Bound: the body receives the task (``self.retry``, ``self.request``).
    assert task.run(value=4) == 8


def test_a_retry_request_becomes_a_celery_retry_carrying_only_the_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    def fake_retry(**options: Any) -> Retry:
        calls.append(options)
        raise Retry("retrying")

    monkeypatch.setattr(ask_for_retry.task, "retry", fake_retry)

    with pytest.raises(Retry):
        ask_for_retry.task.run(value=1)

    (options,) = calls
    assert options["countdown"] == 7.5
    assert options["kwargs"] == {"value": 1}
    assert options["max_retries"] == 4
    assert isinstance(options["exc"], TaskRetryError)
    assert str(options["exc"]) == "ClassifierUnavailableError: unavailable"


def test_a_permanent_error_rejects_the_message_without_requeue() -> None:
    with capture_module_logs(runtime) as logs, pytest.raises(Reject) as rejected:
        refuse.task.run(value=1)

    assert rejected.value.requeue is False
    assert rejected.value.reason == "unknown event type 'thing.happened'"
    assert logs[-1]["event"] == "task_rejected"


def test_retry_requests_validate_their_countdown() -> None:
    with pytest.raises(ValueError, match="countdown"):
        RetryRequested(countdown=-1, reason="x")
    request = RetryRequested(countdown=0, reason="OSError: storage unavailable")
    assert (request.countdown, request.reason) == (0, "OSError: storage unavailable")
