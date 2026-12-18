"""``messages.service.notification_target``: whether a ``message.sent`` still
notifies its recipient, read under ``FOR SHARE`` of the recipient's
participant row (it serialises with a concurrent read marker update)."""

from __future__ import annotations

import asyncio
import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import db
from app.modules.auth.models import User
from app.modules.messages.models import DmParticipant
from app.modules.messages.service import notification_target
from tests.factories.auth import create_user
from tests.factories.messages import add_message, create_conversation, set_participant
from tests.locks import backend_pid, wait_until_blocked

pytestmark = pytest.mark.usefixtures("worker_resources")


async def test_a_fresh_message_targets_its_recipient(
    session: AsyncSession, recipient: User
) -> None:
    sender = await create_user(session)
    conversation = await create_conversation(session, sender.id, recipient.id)
    first = await add_message(session, conversation.id, sender.id)
    second = await add_message(session, conversation.id, sender.id)
    await set_participant(session, conversation.id, recipient.id, last_read_seq=first.seq)

    assert await notification_target(session, message_id=second.id, recipient_id=recipient.id)
    assert not await notification_target(session, message_id=first.id, recipient_id=recipient.id)
    # Not a participant, unknown message.
    outsider = await create_user(session)
    assert not await notification_target(session, message_id=second.id, recipient_id=outsider.id)
    assert not await notification_target(
        session, message_id=uuid.uuid4(), recipient_id=recipient.id
    )
    await session.commit()


async def test_a_concurrent_read_marker_is_seen_after_it_commits(
    session: AsyncSession, recipient: User
) -> None:
    sender = await create_user(session)
    conversation = await create_conversation(session, sender.id, recipient.id)
    message = await add_message(session, conversation.id, sender.id)
    conversation_id, recipient_id, message_id = conversation.id, recipient.id, message.id

    async with db.sessionmaker() as reader, db.sessionmaker() as consumer:
        # mark_read locks the participant row FOR UPDATE and advances the marker.
        await reader.execute(
            sa.select(DmParticipant.user_id)
            .where(
                DmParticipant.conversation_id == conversation_id,
                DmParticipant.user_id == recipient_id,
            )
            .with_for_update()
        )
        await set_participant(
            reader, conversation_id, recipient_id, last_read_seq=message.seq, commit=False
        )

        check = asyncio.create_task(
            notification_target(consumer, message_id=message_id, recipient_id=recipient_id)
        )
        await wait_until_blocked(session, check, holder_pid=await backend_pid(reader))
        await reader.commit()

        assert await check is False
        await consumer.rollback()
