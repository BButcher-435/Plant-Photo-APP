"""The erasure step table and runner (contract 9.10.2) without a database."""

from __future__ import annotations

import math
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast

import pytest

from app.core.config import Settings
from app.modules.settings import erasure


def _context(settings: Settings, *, deadline: float = math.inf, factory: Any = None) -> Any:
    return erasure.ErasureContext(
        user_id=uuid.uuid4(),
        session_factory=cast(Any, factory),
        settings=settings,
        feed_store=cast(Any, None),
        redis=cast(Any, None),
        deadline=deadline,
    )


def test_the_steps_run_in_the_contract_order() -> None:
    assert [name for name, _ in erasure.ERASURE_STEPS] == [
        "feed",
        "messages",
        "social",
        "notifications",
        "journal",
        "badges",
        "contests",
        "observations",
        "media",
        "support",
        "auth",
    ]
    assert len({step for _, step in erasure.ERASURE_STEPS}) == len(erasure.ERASURE_STEPS)


async def test_the_run_stops_at_the_first_incomplete_step(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    ran: list[str] = []

    def step(name: str, *, complete: bool) -> erasure.ErasureStep:
        async def run(ctx: erasure.ErasureContext) -> bool:
            ran.append(name)
            return complete

        return run

    monkeypatch.setattr(
        erasure,
        "ERASURE_STEPS",
        (
            ("first", step("first", complete=True)),
            ("second", step("second", complete=False)),
            ("third", step("third", complete=True)),
        ),
    )

    assert await erasure.run_erasure(_context(settings)) is False
    assert ran == ["first", "second"]


async def test_a_complete_run_runs_every_step(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    ran: list[str] = []

    async def done(ctx: erasure.ErasureContext) -> bool:
        ran.append("step")
        return True

    monkeypatch.setattr(erasure, "ERASURE_STEPS", (("a", done), ("b", done)))

    assert await erasure.run_erasure(_context(settings)) is True
    assert ran == ["step", "step"]


class _Session:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    async def commit(self) -> None:
        self.log.append("commit")


def _factory(log: list[str]) -> Any:
    @asynccontextmanager
    async def open_session() -> AsyncIterator[_Session]:
        log.append("open")
        yield _Session(log)

    return open_session


async def test_a_batch_runs_in_its_own_transaction_until_nothing_is_left(
    settings: Settings,
) -> None:
    log: list[str] = []
    counts = iter([3, 2, 0])

    async def work(session: Any) -> int:
        log.append("work")
        return next(counts)

    assert await erasure._repeat(_context(settings, factory=_factory(log)), work) is True
    assert log == ["open", "work", "commit"] * 3


async def test_an_expired_deadline_starts_no_batch(settings: Settings) -> None:
    log: list[str] = []

    async def work(session: Any) -> int:
        log.append("work")
        return 1

    context = _context(settings, deadline=-math.inf, factory=_factory(log))

    assert context.expired()
    assert await erasure._repeat(context, work) is False
    assert log == []


def test_the_batch_size_is_configured(settings: Settings) -> None:
    assert _context(settings).batch_size == settings.account.erasure_batch_size


def test_the_lock_key_names_the_user() -> None:
    user_id = uuid.UUID("01890000-0000-7000-8000-000000000001")

    assert erasure.erasure_lock_key("circuif", user_id) == f"circuif:account:erasure:{user_id}"


def test_every_lock_has_its_own_token() -> None:
    first = erasure.ErasureLock(cast(Any, None), "key", ttl_seconds=1.0)
    second = erasure.ErasureLock(cast(Any, None), "key", ttl_seconds=1.0)

    assert first.token != second.token
    assert len(first.token) == 32


def test_the_sweep_report_counts() -> None:
    assert erasure.SweepReport().as_dict() == {"erased": 0, "incomplete": 0, "skipped": 0}
    assert erasure.SweepReport(erased=2, incomplete=1, skipped=3).as_dict() == {
        "erased": 2,
        "incomplete": 1,
        "skipped": 3,
    }
