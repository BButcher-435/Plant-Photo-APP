"""A real prefork worker relays the outbox when kicked.

The production worker command consumes the ``outbox_relay`` queue; a kick
(``request_relay_sync``, what workers call after a commit) makes its pool
child run ``circuif.outbox.relay`` on the async runtime that
``worker_process_init`` created, which publishes the pending event to the
``verification`` queue and marks the row published.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.events.enums import OutboxStatus
from app.events.models import OutboxEvent
from app.events.publisher import dispatch_task_id, request_relay_sync
from app.workers.celery_app import OUTBOX_RELAY_QUEUE_NAME, celery_app
from tests.integration.events.helpers import purged_queue, record, submitted, take_messages
from tests.integration.workers.helpers import WorkerProcess, run_worker

pytestmark = pytest.mark.slow

_RELAY_TIMEOUT_SECONDS = 30


@pytest.fixture(scope="module")
def relay_worker(
    test_broker_url: str, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[WorkerProcess]:
    with purged_queue(test_broker_url, OUTBOX_RELAY_QUEUE_NAME):
        pass
    with run_worker(
        celery_app,
        tmp_path_factory.mktemp("relay-worker"),
        env={"CIRCUIF_BROKER__URL": test_broker_url},
        queues=[OUTBOX_RELAY_QUEUE_NAME],
    ) as worker:
        yield worker


async def _status(session: AsyncSession, event_id: object) -> OutboxStatus | None:
    await session.rollback()
    return await session.scalar(sa.select(OutboxEvent.status).where(OutboxEvent.id == event_id))


async def test_a_kick_makes_the_worker_relay_the_outbox(
    relay_worker: WorkerProcess,
    session: AsyncSession,
    settings: Settings,
    test_broker_url: str,
) -> None:
    kicks_on = settings.model_copy(
        update={"outbox": settings.outbox.model_copy(update={"kick_on_commit": True})}
    )
    with purged_queue(test_broker_url, "verification") as connection:
        (event_id,) = await record(session, [submitted()])
        started = time.monotonic()

        assert await asyncio.to_thread(request_relay_sync, kicks_on, app=celery_app)
        messages = await asyncio.to_thread(
            take_messages, connection, "verification", 1, _RELAY_TIMEOUT_SECONDS
        )
        elapsed = time.monotonic() - started

    assert messages, f"nothing was relayed within {_RELAY_TIMEOUT_SECONDS} s:\n{relay_worker.log()}"
    (message,) = messages
    assert message.headers["id"] == dispatch_task_id(event_id, "verification")
    assert await _status(session, event_id) is OutboxStatus.PUBLISHED
    # Well within the FOG-2 budget of 5 s from the commit to the consumer queue.
    assert elapsed < 5, elapsed
    log = relay_worker.log()
    assert "worker_runtime_init_failed" not in log
    assert "outbox_relay_failed" not in log
