"""Retention of notifications (``circuif.maintenance.notifications_purge``)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.modules.auth.models import User
from app.modules.notifications.service import purge_read_notifications
from app.workers.projections import purge_run
from tests.factories.notifications import create_notification, notifications_of

RETENTION = timedelta(days=180)


async def _ages(session: AsyncSession, recipient: User) -> dict[str, object]:
    now = datetime.now(UTC)
    old = now - RETENTION - timedelta(days=1)
    recent = now - RETENTION + timedelta(days=1)
    rows = {
        "old_read": await create_notification(
            session, user_id=recipient.id, created_at=old, read_at=old + timedelta(hours=1)
        ),
        "old_unread": await create_notification(session, user_id=recipient.id, created_at=old),
        "recent_read": await create_notification(
            session, user_id=recipient.id, created_at=recent, read_at=recent
        ),
        "recent_unread": await create_notification(
            session, user_id=recipient.id, created_at=recent
        ),
    }
    return {name: row.id for name, row in rows.items()}


async def test_only_old_read_notifications_are_purged(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    recipient: User,
) -> None:
    ids = await _ages(session, recipient)

    deleted = await purge_read_notifications(session_factory, older_than=RETENTION)

    assert deleted == 1
    remaining = {row.id for row in await notifications_of(session, recipient.id)}
    assert remaining == {ids["old_unread"], ids["recent_read"], ids["recent_unread"]}


async def test_the_purge_works_in_bounded_batches(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    recipient: User,
) -> None:
    old = datetime.now(UTC) - RETENTION - timedelta(days=3)
    for _ in range(5):
        await create_notification(session, user_id=recipient.id, created_at=old, read_at=old)

    first = await purge_read_notifications(
        session_factory, older_than=RETENTION, batch_size=2, max_batches=2
    )
    rest = await purge_read_notifications(session_factory, older_than=RETENTION, batch_size=2)

    assert (first, rest) == (4, 1)
    assert await notifications_of(session, recipient.id) == []


async def test_the_task_run_purges_through_the_worker_database(
    session: AsyncSession, worker_resources: Settings, recipient: User
) -> None:
    ids = await _ages(session, recipient)

    assert await purge_run() == 1

    remaining = {row.id for row in await notifications_of(session, recipient.id)}
    assert ids["old_read"] not in remaining
    assert len(remaining) == 3
