"""``python -m app.cli outbox-requeue --dead [--event-type TYPE]``."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli import main
from app.core.config import get_settings
from app.events.enums import OutboxStatus
from app.events.events import ObservationDeleted
from app.events.models import OutboxEvent
from tests.integration.events.helpers import load, record, submitted


async def _kill(session: AsyncSession, ids: list[uuid.UUID]) -> None:
    await session.execute(
        sa.update(OutboxEvent)
        .where(OutboxEvent.id.in_(ids))
        .values(status=OutboxStatus.DEAD, attempts=10, last_error="ValueError: failed")
    )
    await session.commit()


@pytest.fixture
def unreachable_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(
        "CIRCUIF_DATABASE__URL", "postgresql+asyncpg://circuif:circuif@127.0.0.1:1/circuif_test"
    )
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


async def test_requeue_resets_dead_events_of_one_type_then_all(session: AsyncSession) -> None:
    submitted_ids = await record(session, [submitted(), submitted()])
    deleted = ObservationDeleted(
        observation_id=uuid.uuid4(), user_id=uuid.uuid4(), was_verified=False
    )
    (deleted_id,) = await record(session, [deleted])
    await _kill(session, [*submitted_ids, deleted_id])

    # main() runs its own event loop (asyncio.run), so call it off this loop.
    by_type = await asyncio.to_thread(
        main, ["outbox-requeue", "--dead", "--event-type", "observation.submitted"]
    )

    assert by_type == 0
    rows = await load(session, [*submitted_ids, deleted_id])
    assert [(row.status, row.attempts) for row in rows] == [
        (OutboxStatus.PENDING, 0),
        (OutboxStatus.PENDING, 0),
        (OutboxStatus.DEAD, 10),
    ]

    assert await asyncio.to_thread(main, ["outbox-requeue", "--dead"]) == 0
    (row,) = await load(session, [deleted_id])
    assert (row.status, row.attempts) == (OutboxStatus.PENDING, 0)
    # Idempotent: nothing left to requeue is still a success.
    assert await asyncio.to_thread(main, ["outbox-requeue", "--dead"]) == 0
    assert row.available_at <= datetime.now(UTC)


def test_requeue_requires_the_dead_selection() -> None:
    with pytest.raises(SystemExit) as exited:
        main(["outbox-requeue"])

    assert exited.value.code == 2


@pytest.mark.usefixtures("unreachable_database")
def test_requeue_fails_with_exit_code_1_when_the_database_is_unreachable() -> None:
    assert main(["outbox-requeue", "--dead"]) == 1
