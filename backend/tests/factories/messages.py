"""Direct messages for tests: conversations, participants and messages with sequences.

Rows are inserted directly and committed unless ``commit=False``.
``create_conversation`` stores the ordered pair with both participant rows;
``add_message`` assigns the conversation's next ``seq`` (and advances
``dm_conversations.last_seq`` and ``last_message_at``) like a send would, but
touches no unread counter, sync log or read marker: tests that need those set
them explicitly with ``set_participant``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import uuid7
from app.modules.messages.enums import MessageKind, SyncEventKind
from app.modules.messages.models import (
    DirectMessage,
    DmConversation,
    DmParticipant,
    DmSyncEvent,
    DmSyncState,
)


async def create_conversation(
    session: AsyncSession,
    first_id: uuid.UUID,
    second_id: uuid.UUID,
    *,
    commit: bool = True,
) -> DmConversation:
    """The conversation of the two users (ordered pair) with both participant rows."""
    low, high = sorted([first_id, second_id])
    conversation = DmConversation(id=uuid7(), user_low_id=low, user_high_id=high)
    session.add(conversation)
    await session.flush()
    session.add_all(
        DmParticipant(conversation_id=conversation.id, user_id=user_id) for user_id in (low, high)
    )
    await session.flush()
    if commit:
        await session.commit()
    return conversation


async def add_message(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    sender_id: uuid.UUID,
    *,
    kind: MessageKind = MessageKind.TEXT,
    body: str | None = "Merhaba!",
    media_id: uuid.UUID | None = None,
    observation_id: uuid.UUID | None = None,
    client_message_id: uuid.UUID | None = None,
    deleted: bool = False,
    created_at: datetime | None = None,
    commit: bool = True,
) -> DirectMessage:
    """Insert a message with the conversation's next sequence number."""
    now = created_at or datetime.now(UTC)
    seq = await session.scalar(
        sa.update(DmConversation)
        .where(DmConversation.id == conversation_id)
        .values(last_seq=DmConversation.last_seq + 1, last_message_at=now)
        .returning(DmConversation.last_seq)
        .execution_options(synchronize_session=False)
    )
    assert seq is not None, "unknown conversation"
    message = DirectMessage(
        id=uuid7(),
        conversation_id=conversation_id,
        sender_id=sender_id,
        seq=seq,
        client_message_id=client_message_id or uuid.uuid4(),
        kind=kind,
        body=body,
        media_id=media_id,
        observation_id=observation_id,
        deleted_at=now if deleted else None,
        created_at=now,
    )
    session.add(message)
    await session.flush()
    if commit:
        await session.commit()
    return message


async def set_participant(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    commit: bool = True,
    **values: Any,
) -> None:
    """Update one participant row (``last_read_seq=..., is_muted=..., unread_count=...``)."""
    await session.execute(
        sa.update(DmParticipant)
        .where(DmParticipant.conversation_id == conversation_id, DmParticipant.user_id == user_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if commit:
        await session.commit()


async def add_sync_event(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    kind: SyncEventKind,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID | None = None,
    commit: bool = True,
) -> int:
    """Append one entry to the user's sync log; returns its sequence number."""
    state = await session.get(DmSyncState, user_id)
    if state is None:
        state = DmSyncState(user_id=user_id, last_seq=0, purged_through_seq=0)
        session.add(state)
        await session.flush()
    state.last_seq += 1
    session.add(
        DmSyncEvent(
            user_id=user_id,
            seq=state.last_seq,
            kind=kind,
            conversation_id=conversation_id,
            message_id=message_id,
        )
    )
    await session.flush()
    seq = state.last_seq
    if commit:
        await session.commit()
    return seq
