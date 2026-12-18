"""Account erasure step E2: ``erase_user_messages`` (sections 8.12 and 15.8)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import db
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User, UserProfile
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.messages import service
from app.modules.messages.models import (
    DirectMessage,
    DmConversation,
    DmParticipant,
    DmSyncEvent,
    DmSyncState,
)
from app.modules.observations.enums import ObservationStatus
from tests.factories.media import create_uploaded_media
from tests.factories.observations import create_observation
from tests.factories.species import create_species
from tests.integration.messages.conftest import (
    API,
    ActorFactory,
    chat,
    conversation,
    history,
    send,
    send_text,
    sync_page,
)


async def _erase(user_id: uuid.UUID, *, limit: int) -> int:
    """One erasure call in its own transaction (like step E2); returns ``processed``."""
    async with db.session() as session:
        result = await service.erase_user_messages(
            session, user_id, now=datetime.now(UTC), limit=limit
        )
        await session.commit()
    return result.processed


async def _erase_all(user_id: uuid.UUID, *, limit: int) -> int:
    calls = 0
    while await _erase(user_id, limit=limit):
        calls += 1
        assert calls < 50, "the erasure does not converge"
    return calls


async def test_the_users_messages_are_wiped_and_their_side_removed(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    erased, wolf, vera = await actors(), await actors(), await actors()
    with_wolf = await chat(client, session, erased, wolf)
    with_vera = await chat(client, session, erased, vera)
    species = await create_species(session)
    observation = await create_observation(
        session, user_id=erased.id, status=ObservationStatus.VERIFIED, species_id=species.id
    )
    media_id = await create_uploaded_media(
        session, owner_id=erased.id, purpose=MediaPurpose.MESSAGE
    )
    await send_text(client, erased, with_wolf, "Ilk")
    photo = await send(client, erased, with_wolf, kind="image", media_id=media_id)
    assert photo.status_code == 201
    card = await send(
        client, erased, with_wolf, kind="observation_card", observation_id=observation.id
    )
    assert card.status_code == 201
    reply = await send_text(client, wolf, with_wolf, "Cevap")
    await send_text(client, erased, with_wolf, "Son")
    await send_text(client, erased, with_vera, "Vera'ya")
    wolf_cursor = (await sync_page(client, wolf))["cursor"]
    # Wolf's reply read the three messages before it: "Son" is the one unread.
    assert (await conversation(client, wolf, with_wolf))["unread_count"] == 1

    # The request transaction of the deletion: a tombstone without personal data.
    await session.execute(sa.delete(UserProfile).where(UserProfile.user_id == erased.id))
    await session.execute(
        sa.update(User)
        .where(User.id == erased.id)
        .values(
            status=UserStatus.DELETED,
            email=None,
            password_hash=None,
            deleted_at=sa.func.now(),
        )
    )
    await session.commit()
    calls = await _erase_all(erased.id, limit=2)
    assert calls >= 4
    assert await _erase(erased.id, limit=2) == 0

    wiped = (
        await session.execute(
            sa.select(
                DirectMessage.body,
                DirectMessage.media_id,
                DirectMessage.observation_id,
                DirectMessage.deleted_at,
            ).where(DirectMessage.sender_id == erased.id)
        )
    ).all()
    assert len(wiped) == 5
    assert all(row[:3] == (None, None, None) and row[3] is not None for row in wiped)
    kept = await session.scalar(
        sa.select(DirectMessage.body).where(DirectMessage.id == uuid.UUID(reply["id"]))
    )
    assert kept == "Cevap"
    status = await session.scalar(sa.select(MediaAsset.status).where(MediaAsset.id == media_id))
    assert status is MediaStatus.DELETED
    participants = await session.scalar(
        sa.select(sa.func.count())
        .select_from(DmParticipant)
        .where(DmParticipant.user_id == erased.id)
    )
    assert participants == 0
    for table in (DmSyncEvent, DmSyncState):
        remaining = await session.scalar(
            sa.select(sa.func.count()).select_from(table).where(table.user_id == erased.id)
        )
        assert remaining == 0
    await session.commit()

    shown = await conversation(client, wolf, with_wolf)
    assert shown["counterpart"] is None
    assert shown["can_send"] is False
    assert shown["unread_count"] == 0
    items = (await history(client, wolf, with_wolf, limit=50))["items"]
    assert [item["deleted"] for item in items] == [True, False, True, True, True]
    synced = (await sync_page(client, wolf, wolf_cursor))["items"]
    assert sorted(item["type"] for item in synced) == ["conversation", *["message"] * 4]
    assert (
        next(item for item in synced if item["type"] == "conversation")["conversation"][
            "counterpart"
        ]
        is None
    )
    refused = await send(client, wolf, with_wolf, body="Orada misin?")
    assert refused.status_code == 403


async def test_the_erasure_does_not_deadlock_with_concurrent_writes(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    erased = await actors()
    wolf = await actors()
    vera = await actors()  # created after Wolf: wolf.id < vera.id
    assert wolf.id < vera.id
    c2 = await chat(client, session, erased, wolf)
    c3 = await chat(client, session, vera, wolf)
    for index in range(30):
        await send_text(client, erased, c2, f"Mesaj {index}")
    await send_text(client, wolf, c2, "Wolf")

    async def erase() -> None:
        await _erase_all(erased.id, limit=5)

    async def clear() -> None:
        for _ in range(5):
            response = await client.delete(f"{API}/conversations/{c2}", headers=wolf.headers)
            assert response.status_code in {204, 404}
            await send_text(client, vera, c3, "Ara")

    async def chatter() -> None:
        for index in range(10):
            await send_text(client, vera, c3, f"Vera {index}")

    await asyncio.gather(erase(), clear(), chatter())
    assert await _erase(erased.id, limit=5) == 0
    vera_messages = await session.scalar(
        sa.select(sa.func.count())
        .select_from(DirectMessage)
        .where(DirectMessage.sender_id == vera.id)
    )
    assert vera_messages == 15


async def test_a_conversation_whose_both_sides_are_erased_is_deleted(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    first, second = await actors(), await actors()
    conversation_id = await chat(client, session, first, second)
    await send_text(client, first, conversation_id, "Bir")
    await send_text(client, second, conversation_id, "Iki")
    await _erase_all(first.id, limit=10)
    assert await session.scalar(sa.select(sa.func.count()).select_from(DmConversation)) == 1
    await session.commit()
    await _erase_all(second.id, limit=10)
    assert await session.scalar(sa.select(sa.func.count()).select_from(DmConversation)) == 0
    assert await session.scalar(sa.select(sa.func.count()).select_from(DirectMessage)) == 0
