"""The per-user sync log (``dm_sync_events``, ``dm_sync_states``; decision D31).

Every user has an ordered, gapless log of the changes that concern them:
``message`` (sent, unsent, removed or wiped), ``read`` (a read marker of one
of their conversations moved) and ``conversation`` (mute, archive, clear,
acceptance, the counterpart's erasure). Entries hold ids only; the content is
rendered at read time for the reader (``rendering.render_sync_events``).

:func:`append_sync_events` groups drafts by user and processes users in
ascending id. Per user it raises ``dm_sync_states.last_seq`` by the number of
drafts with one upsert (``INSERT ... ON CONFLICT DO UPDATE ... RETURNING``,
which also returns the user's oldest entry) and assigns ``last_seq - n + 1 ..
last_seq``; one insert then stores the entries of every user. The state row
stays locked until the transaction ends, so a user's sequence numbers are
gapless and commit in order: a reader of ``seq > c`` always sees a prefix of
the log. While it holds the lock, and only when the oldest entry is older than
``messages.sync_retention_days``, it purges at most
``messages.sync_purge_batch_size`` of the user's oldest expired entries
(always a prefix of the log) and raises ``purged_through_seq`` to the largest
purged sequence (lazy retention, no beat task). A cursor below
``purged_through_seq`` may have missed purged entries: :func:`read_sync_events`
answers 410 ``sync_cursor_expired`` and the client re-bootstraps.

Cursors are signed (:mod:`app.core.pagination`) with scope
``messages.sync`` and the key ``[user_id, seq]``: another user's, a tampered
or a foreign-scope cursor is 422 ``invalid_cursor``.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from http import HTTPStatus
from typing import Any, Final, cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.pagination import CursorCodec, InvalidCursorError
from app.modules.messages.enums import SyncEventKind
from app.modules.messages.models import DmSyncEvent, DmSyncState

__all__ = [
    "SYNC_CURSOR_SCOPE",
    "SyncBatch",
    "SyncCursorExpiredError",
    "SyncDraft",
    "SyncEventRow",
    "SyncState",
    "append_sync_events",
    "decode_sync_cursor",
    "encode_sync_cursor",
    "read_sync_events",
    "sync_state",
]

SYNC_CURSOR_SCOPE: Final = "messages.sync"


class SyncCursorExpiredError(AppError):
    """The cursor points before the purged part of the log: re-bootstrap."""

    status_code = HTTPStatus.GONE
    default_code = "sync_cursor_expired"
    default_detail = "The sync cursor has expired; load the inbox again and use a fresh cursor."


@dataclass(frozen=True, slots=True)
class SyncDraft:
    """One entry to append to ``user_id``'s log."""

    user_id: uuid.UUID
    kind: SyncEventKind
    conversation_id: uuid.UUID
    message_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class SyncEventRow:
    """One stored entry of a user's log."""

    seq: int
    kind: SyncEventKind
    conversation_id: uuid.UUID
    message_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class SyncState:
    """A user's log counters (zero for a user without entries)."""

    last_seq: int
    purged_through_seq: int


@dataclass(frozen=True, slots=True)
class SyncBatch:
    """Entries after a cursor; ``cursor_seq`` is the last scanned sequence (the next cursor)."""

    events: tuple[SyncEventRow, ...]
    cursor_seq: int
    has_more: bool


def encode_sync_cursor(codec: CursorCodec, user_id: uuid.UUID, seq: int) -> str:
    """The signed cursor of ``user_id``'s log after ``seq``."""
    return codec.encode(SYNC_CURSOR_SCOPE, [user_id, seq])


def decode_sync_cursor(codec: CursorCodec, cursor: str, *, user_id: uuid.UUID) -> int:
    """The sequence of ``cursor``; :class:`InvalidCursorError` unless it is ``user_id``'s."""
    owner, seq = codec.decode(cursor, scope=SYNC_CURSOR_SCOPE, types=(uuid.UUID, int))
    if owner != user_id or not isinstance(seq, int) or seq < 0:
        raise InvalidCursorError
    return seq


def _grouped(drafts: Iterable[SyncDraft]) -> dict[uuid.UUID, list[SyncDraft]]:
    by_user: dict[uuid.UUID, list[SyncDraft]] = defaultdict(list)
    for draft in drafts:
        by_user[draft.user_id].append(draft)
    return by_user


async def _purge_expired(
    session: AsyncSession, user_id: uuid.UUID, *, cutoff: datetime, batch_size: int
) -> None:
    """Delete the oldest expired entries of the user (a prefix) and record the bound.

    Called only when the user's oldest entry is older than ``cutoff`` (the
    append's upsert returns it, so an active log costs no read here). Reads
    at most ``batch_size`` entries in sequence order (primary key) and purges
    the leading run older than ``cutoff``, so the purged part is always a
    prefix of the log even if ``created_at`` is not monotonic in ``seq``.
    """
    rows = (
        await session.execute(
            sa.select(DmSyncEvent.seq, DmSyncEvent.created_at)
            .where(DmSyncEvent.user_id == user_id)
            .order_by(DmSyncEvent.seq)
            .limit(batch_size)
        )
    ).all()
    bound: int | None = None
    for row in rows:
        if row.created_at >= cutoff:
            break
        bound = row.seq
    if bound is None:
        return
    await session.execute(
        sa.delete(DmSyncEvent)
        .where(DmSyncEvent.user_id == user_id, DmSyncEvent.seq <= bound)
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        sa.update(DmSyncState)
        .where(DmSyncState.user_id == user_id)
        .values(purged_through_seq=sa.func.greatest(DmSyncState.purged_through_seq, bound))
        .execution_options(synchronize_session=False)
    )


# The ``created_at`` of the oldest entry of each upserted state row's user, read in the
# upsert's RETURNING (a correlated subquery over the inserted or updated row).
_OLDEST_ENTRY: Final = sa.literal_column(
    "(SELECT oldest.created_at FROM dm_sync_events AS oldest"
    " WHERE oldest.user_id = dm_sync_states.user_id ORDER BY oldest.seq LIMIT 1)",
    sa.DateTime(timezone=True),
).label("oldest")


_STATE_TABLE: Final = cast(sa.Table, DmSyncState.__table__)
_EVENT_TABLE: Final = cast(sa.Table, DmSyncEvent.__table__)
_upsert = pg_insert(_STATE_TABLE)
_UPSERT_STATES: Final = _upsert.on_conflict_do_update(
    index_elements=[_STATE_TABLE.c.user_id],
    set_={"last_seq": _STATE_TABLE.c.last_seq + _upsert.excluded.last_seq},
).returning(_STATE_TABLE.c.user_id, _STATE_TABLE.c.last_seq, _OLDEST_ENTRY)
_INSERT_EVENTS: Final = sa.insert(_EVENT_TABLE)


async def append_sync_events(
    session: AsyncSession,
    drafts: Sequence[SyncDraft],
    *,
    now: datetime,
    retention_days: int,
    purge_batch_size: int,
) -> dict[uuid.UUID, int]:
    """Append ``drafts`` to their users' logs (module docstring); returns the notices.

    Notices map every user written to the last sequence written for them
    (what :func:`app.modules.messages.realtime.announce` publishes after the
    commit). One upsert takes the users' state rows (lock L3): PostgreSQL
    processes the rows of an ``INSERT ... VALUES`` list in their order, and
    they are listed in ascending user id, so the rows are locked in that
    order as before. One insert then stores every entry (L4).

    The oldest entry returned by the upsert is read with the statement's
    snapshot: after waiting for a concurrent append of the same user it may
    still show an entry that append purged. That only makes
    :func:`_purge_expired` read the log again (with a fresh snapshot); an
    entry newer than the cutoff is never purged, and the real oldest entry is
    never older than the one returned, so no expired prefix is missed.
    """
    cutoff = now - timedelta(days=retention_days)
    grouped = sorted(_grouped(drafts).items())
    if not grouped:
        return {}
    # One parameter set per user: SQLAlchemy renders them as one multi-row VALUES list in
    # this order ("insertmanyvalues"), from a compiled statement it caches.
    states = {
        row.user_id: row
        for row in await session.execute(
            _UPSERT_STATES,
            [
                {"user_id": user_id, "last_seq": len(user_drafts)}
                for user_id, user_drafts in grouped
            ],
        )
    }
    notices: dict[uuid.UUID, int] = {}
    rows: list[dict[str, object]] = []
    expired: list[uuid.UUID] = []
    for user_id, user_drafts in grouped:
        state = states[user_id]
        last_seq: int = state.last_seq
        oldest: datetime | None = state.oldest
        first = last_seq - len(user_drafts) + 1
        rows.extend(
            {
                "user_id": user_id,
                "seq": first + offset,
                "kind": draft.kind,
                "conversation_id": draft.conversation_id,
                "message_id": draft.message_id,
                "created_at": now,
            }
            for offset, draft in enumerate(user_drafts)
        )
        if oldest is not None and oldest < cutoff:
            expired.append(user_id)
        notices[user_id] = last_seq
    await session.execute(_INSERT_EVENTS, rows)
    for user_id in expired:
        await _purge_expired(session, user_id, cutoff=cutoff, batch_size=purge_batch_size)
    return notices


_SYNC_STATE: Final = sa.select(DmSyncState.last_seq, DmSyncState.purged_through_seq).where(
    DmSyncState.user_id == sa.bindparam("sync_user_id")
)


def _build_read_sync_events() -> sa.Select[Any]:
    """The statement of :func:`read_sync_events` (built once, executed with named values):
    the state row and, laterally joined, the page of entries after the cursor."""
    user_id = sa.bindparam("sync_user_id", type_=DmSyncState.user_id.type)
    entries = (
        sa.select(
            DmSyncEvent.seq,
            DmSyncEvent.kind,
            DmSyncEvent.conversation_id,
            DmSyncEvent.message_id,
        )
        .where(DmSyncEvent.user_id == user_id, DmSyncEvent.seq > sa.bindparam("sync_after_seq"))
        .order_by(DmSyncEvent.seq)
        .limit(sa.bindparam("sync_limit", type_=sa.Integer))
        .lateral("entries")
    )
    return (
        sa.select(
            DmSyncState.last_seq,
            DmSyncState.purged_through_seq,
            entries.c.seq,
            entries.c.kind,
            entries.c.conversation_id,
            entries.c.message_id,
        )
        .select_from(DmSyncState)
        .outerjoin(entries, sa.true())
        .where(DmSyncState.user_id == user_id)
        .order_by(entries.c.seq)
    )


_READ_SYNC_EVENTS: Final = _build_read_sync_events()


async def sync_state(session: AsyncSession, user_id: uuid.UUID) -> SyncState:
    """The user's log counters (zeros without a state row)."""
    row = (await session.execute(_SYNC_STATE, {"sync_user_id": user_id})).one_or_none()
    if row is None:
        return SyncState(last_seq=0, purged_through_seq=0)
    return SyncState(last_seq=row.last_seq, purged_through_seq=row.purged_through_seq)


async def read_sync_events(
    session: AsyncSession, *, user_id: uuid.UUID, after_seq: int, limit: int
) -> SyncBatch:
    """At most ``limit`` entries of the user's log after ``after_seq``.

    410 ``sync_cursor_expired`` when ``after_seq`` lies before the purged
    part; 422 ``invalid_cursor`` when it lies beyond the last entry ever
    written (the log was reset).

    The counters and the entries are read by ONE statement, so they come from
    one snapshot: an append that purges a prefix of the log raises
    ``purged_through_seq`` in the same commit as the deletion, so the
    statement either sees both (and a cursor before the purged part answers
    410) or neither (and the entries are still there). A user without a state
    row has no entries either (the erasure deletes both in one transaction).
    """
    rows = (
        await session.execute(
            _READ_SYNC_EVENTS,
            {"sync_user_id": user_id, "sync_after_seq": after_seq, "sync_limit": limit + 1},
        )
    ).all()
    state = (
        SyncState(last_seq=rows[0].last_seq, purged_through_seq=rows[0].purged_through_seq)
        if rows
        else SyncState(last_seq=0, purged_through_seq=0)
    )
    if after_seq < state.purged_through_seq:
        raise SyncCursorExpiredError
    if after_seq > state.last_seq:
        raise InvalidCursorError
    found = [row for row in rows if row.seq is not None]
    events = tuple(
        SyncEventRow(
            seq=row.seq,
            kind=SyncEventKind(row.kind),
            conversation_id=row.conversation_id,
            message_id=row.message_id,
        )
        for row in found[:limit]
    )
    cursor_seq = events[-1].seq if events else after_seq
    return SyncBatch(events=events, cursor_seq=cursor_seq, has_more=len(found) > limit)
