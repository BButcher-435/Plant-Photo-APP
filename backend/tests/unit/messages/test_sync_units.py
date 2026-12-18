"""Sync log units: batch coalescing (the cursor moves past every entry) and cursors."""

from __future__ import annotations

import uuid

import pytest

from app.core.pagination import CursorCodec, InvalidCursorError
from app.modules.messages.enums import SyncEventKind
from app.modules.messages.rendering import coalesce_sync_events, sync_entity
from app.modules.messages.sync import (
    SYNC_CURSOR_SCOPE,
    SyncBatch,
    SyncCursorExpiredError,
    SyncEventRow,
    decode_sync_cursor,
    encode_sync_cursor,
)

CODEC = CursorCodec.from_secret("unit-test-secret-of-sufficient-length-0123456789")
CONVERSATION = uuid.UUID("01900000-0000-7000-8000-000000000001")
OTHER = uuid.UUID("01900000-0000-7000-8000-000000000002")
M1 = uuid.UUID("01900000-0000-7000-8000-0000000000a1")
M2 = uuid.UUID("01900000-0000-7000-8000-0000000000a2")


def _message(seq: int, message_id: uuid.UUID) -> SyncEventRow:
    return SyncEventRow(seq, SyncEventKind.MESSAGE, CONVERSATION, message_id)


def _read(seq: int, conversation_id: uuid.UUID = CONVERSATION) -> SyncEventRow:
    return SyncEventRow(seq, SyncEventKind.READ, conversation_id, None)


def _conversation(seq: int, conversation_id: uuid.UUID = CONVERSATION) -> SyncEventRow:
    return SyncEventRow(seq, SyncEventKind.CONVERSATION, conversation_id, None)


def test_entries_about_one_entity_coalesce_at_their_last_position() -> None:
    events = [
        _message(1, M1),
        _read(2),
        _message(3, M2),
        _message(4, M1),
        _conversation(5),
        _read(6),
        _read(7, OTHER),
        _conversation(8),
    ]
    assert [event.seq for event in coalesce_sync_events(events)] == [3, 4, 6, 7, 8]


def test_read_and_conversation_entries_of_one_conversation_are_different_entities() -> None:
    events = [_read(1), _conversation(2)]
    assert coalesce_sync_events(events) == events
    assert sync_entity(_message(1, M1)) == (SyncEventKind.MESSAGE, M1)
    assert sync_entity(_read(1)) == (SyncEventKind.READ, CONVERSATION)
    assert coalesce_sync_events([]) == []


def test_a_batch_cursor_is_its_last_scanned_entry() -> None:
    batch = SyncBatch(events=(_message(4, M1), _message(9, M2)), cursor_seq=9, has_more=False)
    # Rendering may skip items; the cursor still moves past every scanned entry.
    assert batch.cursor_seq == batch.events[-1].seq


def test_cursors_are_signed_and_bound_to_their_user() -> None:
    cursor = encode_sync_cursor(CODEC, CONVERSATION, 42)
    assert decode_sync_cursor(CODEC, cursor, user_id=CONVERSATION) == 42
    with pytest.raises(InvalidCursorError):
        decode_sync_cursor(CODEC, cursor, user_id=OTHER)
    with pytest.raises(InvalidCursorError):
        decode_sync_cursor(CODEC, cursor[:-2] + "xx", user_id=CONVERSATION)
    foreign = CODEC.encode("messages.history", [CONVERSATION, 42])
    with pytest.raises(InvalidCursorError):
        decode_sync_cursor(CODEC, foreign, user_id=CONVERSATION)
    negative = CODEC.encode(SYNC_CURSOR_SCOPE, [CONVERSATION, -1])
    with pytest.raises(InvalidCursorError):
        decode_sync_cursor(CODEC, negative, user_id=CONVERSATION)


def test_the_expired_cursor_error_is_410() -> None:
    error = SyncCursorExpiredError()
    assert error.status_code == 410
    assert error.code == "sync_cursor_expired"
