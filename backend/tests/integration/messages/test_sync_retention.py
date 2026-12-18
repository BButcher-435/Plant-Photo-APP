"""The lazy retention of the sync log: the retention check reads the log's head only, and a
page read never skips purged entries silently (regressions).

Every append runs the retention check of section 8.4 for each user it
writes. It used to read up to ``messages.sync_purge_batch_size`` entries of
the log on every append, so an active user's sends and reads each fetched up
to 500 rows twice; now the head entry (returned by the state row's upsert)
decides whether there is anything expired to purge at all.

A page read takes the counters and the entries in one statement, so both come
from one snapshot: a purge committed before it answers 410, one committed
after it leaves the page a gapless continuation of the cursor.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import create_engine
from app.modules.messages.enums import SyncEventKind
from app.modules.messages.models import DmSyncEvent, DmSyncState
from app.modules.messages.sync import (
    SyncCursorExpiredError,
    SyncDraft,
    append_sync_events,
    read_sync_events,
)
from tests.factories.auth import create_user

LOG_LENGTH = 600


_LIMIT = re.compile(r"LIMIT (?:\$(?P<param>\d+)|(?P<literal>\d+))")


@contextmanager
def log_reads(session: AsyncSession) -> Iterator[list[Any]]:
    """The LIMIT of every statement that reads ``dm_sync_events`` (a SELECT, or the
    state row's upsert that returns the log's head) on the session's engine."""
    limits: list[Any] = []

    def record(_conn: Any, _cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
        if "FROM dm_sync_events" in statement:
            found = _LIMIT.search(statement)
            if found is None:
                limits.append(None)
            elif found["param"] is not None:
                limits.append(parameters[int(found["param"]) - 1])
            else:
                limits.append(int(found["literal"]))

    engine = session.bind.sync_engine  # type: ignore[union-attr]
    sa.event.listen(engine, "before_cursor_execute", record)
    try:
        yield limits
    finally:
        sa.event.remove(engine, "before_cursor_execute", record)


async def _long_log(session: AsyncSession, user_id: uuid.UUID, *, age: timedelta) -> None:
    created = datetime.now(UTC) - age
    await session.execute(
        sa.insert(DmSyncEvent),
        [
            {
                "user_id": user_id,
                "seq": seq,
                "kind": SyncEventKind.CONVERSATION,
                "conversation_id": uuid.uuid4(),
                "created_at": created,
            }
            for seq in range(1, LOG_LENGTH + 1)
        ],
    )
    await session.execute(sa.insert(DmSyncState).values(user_id=user_id, last_seq=LOG_LENGTH))
    await session.commit()


async def _append(session: AsyncSession, user_id: uuid.UUID, settings: Settings) -> None:
    await append_sync_events(
        session,
        [SyncDraft(user_id, SyncEventKind.CONVERSATION, uuid.uuid4())],
        now=datetime.now(UTC),
        retention_days=settings.messages.sync_retention_days,
        purge_batch_size=settings.messages.sync_purge_batch_size,
    )
    await session.commit()


async def test_an_append_to_a_fresh_log_reads_its_head_only(
    session: AsyncSession, settings: Settings
) -> None:
    user = await create_user(session)
    await _long_log(session, user.id, age=timedelta(days=1))
    engine = create_engine(settings.database, application_name="circuif-tests", null_pool=True)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as writer:
            with log_reads(writer) as limits:
                await _append(writer, user.id, settings)
    finally:
        await engine.dispose()
    assert limits == [1]
    purged = await session.scalar(
        sa.select(DmSyncState.purged_through_seq).where(DmSyncState.user_id == user.id)
    )
    assert purged == 0


async def test_an_append_to_an_expired_log_still_purges_its_expired_prefix(
    session: AsyncSession, settings: Settings
) -> None:
    user = await create_user(session)
    await _long_log(session, user.id, age=timedelta(days=settings.messages.sync_retention_days + 1))
    await _append(session, user.id, settings)
    purged = await session.scalar(
        sa.select(DmSyncState.purged_through_seq).where(DmSyncState.user_id == user.id)
    )
    remaining = await session.scalar(
        sa.select(sa.func.count()).select_from(DmSyncEvent).where(DmSyncEvent.user_id == user.id)
    )
    await session.commit()
    batch = settings.messages.sync_purge_batch_size
    assert purged == batch
    assert remaining == LOG_LENGTH + 1 - batch


class _PurgeBeforeTheLogRead(AsyncSession):
    """A reader session that lets a purging append commit right before it reads the log.

    ``purge`` runs (once) just before the first statement of the session that
    reads ``dm_sync_events``: the interleaving of a concurrent append that
    purges the log while a page is being read.
    """

    purge: Any = None

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        if self.purge is not None and DmSyncEvent.__tablename__ in str(statement):
            purge, self.purge = self.purge, None
            await purge()
        return await super().execute(statement, *args, **kwargs)


async def test_a_purge_committed_before_a_sync_page_is_read_answers_410(
    session: AsyncSession, settings: Settings
) -> None:
    """A cursor before the purged prefix never skips entries silently (regression).

    The page read once took the counters first and the entries in a second
    statement: an append that purged entries 1..10 and committed between the
    two returned only entry 11 for cursor 3, without the 410 that tells the
    client to bootstrap again. The page is one statement now; a purge that
    commits right before it is seen by the counters and the entries alike.
    """
    user = await create_user(session)
    old = datetime.now(UTC) - timedelta(days=settings.messages.sync_retention_days + 10)
    await session.execute(
        sa.insert(DmSyncEvent),
        [
            {
                "user_id": user.id,
                "seq": seq,
                "kind": SyncEventKind.CONVERSATION,
                "conversation_id": uuid.uuid4(),
                "created_at": old,
            }
            for seq in range(1, 11)
        ],
    )
    await session.execute(sa.insert(DmSyncState).values(user_id=user.id, last_seq=10))
    await session.commit()
    engine = create_engine(settings.database, application_name="circuif-tests", null_pool=True)

    async def purging_append() -> None:
        async with AsyncSession(engine, expire_on_commit=False) as writer:
            await _append(writer, user.id, settings)

    try:
        async with _PurgeBeforeTheLogRead(engine, expire_on_commit=False) as reader:
            reader.purge = purging_append
            with pytest.raises(SyncCursorExpiredError):
                await read_sync_events(reader, user_id=user.id, after_seq=3, limit=100)
            assert reader.purge is None
            # The fresh cursor after the purge reads the remaining entry.
            batch = await read_sync_events(reader, user_id=user.id, after_seq=10, limit=100)
    finally:
        await engine.dispose()
    assert [event.seq for event in batch.events] == [11]


async def test_a_sync_page_is_one_snapshot_of_the_counters_and_the_entries(
    session: AsyncSession, settings: Settings
) -> None:
    """The counters and the entries come from one statement: a purge committed right
    after the read cannot make the page skip entries, and the next read sees it."""
    user = await create_user(session)
    old = datetime.now(UTC) - timedelta(days=settings.messages.sync_retention_days + 10)
    await session.execute(
        sa.insert(DmSyncEvent),
        [
            {
                "user_id": user.id,
                "seq": seq,
                "kind": SyncEventKind.CONVERSATION,
                "conversation_id": uuid.uuid4(),
                "created_at": old,
            }
            for seq in range(1, 11)
        ],
    )
    await session.execute(sa.insert(DmSyncState).values(user_id=user.id, last_seq=10))
    await session.commit()
    engine = create_engine(settings.database, application_name="circuif-tests", null_pool=True)
    statements: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    try:
        async with AsyncSession(engine, expire_on_commit=False) as reader:
            sa.event.listen(engine.sync_engine, "before_cursor_execute", record)
            try:
                batch = await read_sync_events(reader, user_id=user.id, after_seq=3, limit=100)
            finally:
                sa.event.remove(engine.sync_engine, "before_cursor_execute", record)
            async with AsyncSession(engine, expire_on_commit=False) as writer:
                await _append(writer, user.id, settings)
            with pytest.raises(SyncCursorExpiredError):
                await read_sync_events(reader, user_id=user.id, after_seq=3, limit=100)
            fresh = await read_sync_events(reader, user_id=user.id, after_seq=10, limit=100)
    finally:
        await engine.dispose()
    assert len(statements) == 1
    assert "dm_sync_states" in statements[0]
    assert "dm_sync_events" in statements[0]
    assert [event.seq for event in batch.events] == list(range(4, 11))
    assert (batch.cursor_seq, batch.has_more) == (10, False)
    assert [event.seq for event in fresh.events] == [11]
