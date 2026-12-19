"""The messaging tables of migration 0005: per-conversation message sequences,
send idempotency keys and the per-user sync log."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.media.enums import MediaPurpose
from app.modules.messages.enums import MessageKind, SyncEventKind
from app.modules.messages.models import DirectMessage, DmConversation, DmSyncEvent, DmSyncState
from tests.factories.auth import create_user
from tests.factories.media import insert_media_asset
from tests.factories.messages import add_message, add_sync_event, create_conversation

pytestmark = pytest.mark.usefixtures("clean_database")


async def test_messages_are_numbered_per_conversation(session: AsyncSession) -> None:
    first = await create_user(session)
    second = await create_user(session)
    third = await create_user(session)
    one = await create_conversation(session, first.id, second.id)
    two = await create_conversation(session, third.id, first.id)

    seqs = [
        (await add_message(session, one.id, first.id)).seq,
        (await add_message(session, one.id, second.id)).seq,
        (await add_message(session, two.id, third.id)).seq,
    ]

    assert seqs == [1, 2, 1]
    rows = await session.execute(sa.select(DmConversation.id, DmConversation.last_seq))
    last = {conversation_id: seq for conversation_id, seq in rows}
    await session.commit()
    assert last == {one.id: 2, two.id: 1}
    duplicate = DirectMessage(
        conversation_id=one.id,
        sender_id=first.id,
        seq=2,
        client_message_id=uuid.uuid4(),
        kind=MessageKind.TEXT,
        body="Tekrar",
    )
    session.add(duplicate)
    with pytest.raises(IntegrityError, match="uq_direct_messages_conversation_id_seq"):
        await session.flush()
    await session.rollback()


async def test_a_client_message_id_is_used_once_per_sender(session: AsyncSession) -> None:
    sender = await create_user(session)
    other = await create_user(session)
    conversation = await create_conversation(session, sender.id, other.id)
    key = uuid.uuid4()
    await add_message(session, conversation.id, sender.id, client_message_id=key)
    # The other participant may reuse the value: keys are per sender.
    await add_message(session, conversation.id, other.id, client_message_id=key)

    with pytest.raises(IntegrityError, match="uq_direct_messages_sender_id_client_message_id"):
        await add_message(session, conversation.id, sender.id, client_message_id=key)
    await session.rollback()


async def test_a_photo_belongs_to_one_message_only(session: AsyncSession) -> None:
    sender = await create_user(session)
    other = await create_user(session)
    conversation = await create_conversation(session, sender.id, other.id)
    media_id = await insert_media_asset(session, purpose=MediaPurpose.MESSAGE, owner_id=sender.id)
    photo = {"kind": MessageKind.IMAGE, "body": None, "media_id": media_id}
    await add_message(session, conversation.id, sender.id, **photo)

    with pytest.raises(IntegrityError, match="uq_direct_messages_media_id"):
        await add_message(session, conversation.id, sender.id, **photo)
    await session.rollback()


async def test_the_sync_log_is_numbered_per_user_and_outlives_messages(
    session: AsyncSession,
) -> None:
    user = await create_user(session)
    other = await create_user(session)
    conversation = await create_conversation(session, user.id, other.id)
    message = await add_message(session, conversation.id, other.id)

    seqs = [
        await add_sync_event(
            session,
            user.id,
            kind=SyncEventKind.MESSAGE,
            conversation_id=conversation.id,
            message_id=message.id,
        ),
        await add_sync_event(
            session, user.id, kind=SyncEventKind.CONVERSATION, conversation_id=conversation.id
        ),
        await add_sync_event(
            session,
            other.id,
            kind=SyncEventKind.MESSAGE,
            conversation_id=conversation.id,
            message_id=message.id,
        ),
    ]
    await session.execute(sa.delete(DirectMessage).where(DirectMessage.id == message.id))
    await session.commit()

    assert seqs == [1, 2, 1]
    rows = await session.execute(
        sa.select(DmSyncEvent.user_id, DmSyncEvent.seq, DmSyncEvent.message_id)
    )
    entries = [(user_id, seq, message_id) for user_id, seq, message_id in rows]
    states = {
        user_id: seq
        for user_id, seq in await session.execute(
            sa.select(DmSyncState.user_id, DmSyncState.last_seq)
        )
    }
    await session.commit()
    assert sorted(entries) == sorted(
        [(user.id, 1, message.id), (user.id, 2, None), (other.id, 1, message.id)]
    )
    assert states == {user.id: 2, other.id: 1}


async def test_a_message_entry_needs_its_message_id(session: AsyncSession) -> None:
    user = await create_user(session)
    other = await create_user(session)
    conversation = await create_conversation(session, user.id, other.id)

    with pytest.raises(IntegrityError, match="ck_dm_sync_events_message_has_id"):
        await add_sync_event(
            session, user.id, kind=SyncEventKind.MESSAGE, conversation_id=conversation.id
        )
    await session.rollback()
