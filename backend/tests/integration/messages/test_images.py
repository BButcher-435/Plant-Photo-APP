"""Direct-message photos: processed private without EXIF, moderated, originals purged (D39, D72)."""

from __future__ import annotations

import uuid

import httpx
import pytest
import sqlalchemy as sa
import sqlalchemy.orm
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.storage import Bucket
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset, MediaEmbedding
from app.modules.messages.models import DirectMessage
from app.modules.settings.enums import MessagePermission
from tests.factories.media import create_uploaded_media, image_bytes
from tests.factories.moderation import (
    REJECT_ALL_IMAGES,
    REJECT_ALL_TEXT,
    UNAVAILABLE_IMAGES,
    UNAVAILABLE_TEXT,
    with_moderation,
)
from tests.factories.settings import set_user_settings
from tests.factories.social import block
from tests.integration.messages.conftest import (
    API,
    ActorFactory,
    bucket_keys,
    chat,
    issue_token,
    open_conversation,
    running_app,
    send,
)
from tests.privacy import assert_no_raw_location

# A photo taken near Manisa: its EXIF GPS must never surface anywhere.
GPS = (38.6213, 27.3879, 512.0)


async def _media(session: AsyncSession, owner_id: uuid.UUID, seed: int = 3) -> uuid.UUID:
    return await create_uploaded_media(
        session,
        owner_id=owner_id,
        purpose=MediaPurpose.MESSAGE,
        data=image_bytes(seed, gps=GPS),
    )


async def _objects(bucket: Bucket, media_id: uuid.UUID, prefix: str = "") -> set[str]:
    """The objects of one asset (the session's buckets are shared by every test)."""
    return {key for key in await bucket_keys(bucket, prefix) if str(media_id) in key}


async def _asset(session: AsyncSession, media_id: uuid.UUID) -> MediaAsset:
    asset = await session.scalar(
        sa.select(MediaAsset)
        .where(MediaAsset.id == media_id)
        .options(sa.orm.undefer(MediaAsset.exif))
        .execution_options(populate_existing=True)
    )
    assert asset is not None
    await session.commit()
    return asset


async def test_a_photo_is_processed_private_without_exif_or_embedding(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    media_id = await _media(session, ayse.id)
    response = await send(
        client, ayse, conversation_id, kind="image", media_id=media_id, body="Bugunku manzara"
    )
    assert response.status_code == 201, response.text
    sent = response.json()
    attachment = sent["attachment"]
    assert attachment["status"] == "ready"
    image = attachment["image"]
    assert image["thumb_url"] and image["display_url"] and image["expires_at"]
    assert "X-Amz-Signature" in image["display_url"]
    assert sent["body"] == "Bugunku manzara"
    assert_no_raw_location(sent, latitude=GPS[0], longitude=GPS[1], altitude_m=GPS[2])

    asset = await _asset(session, media_id)
    assert asset.status is MediaStatus.PROCESSED
    assert asset.exif is None
    assert asset.captured_at is None
    assert asset.attached_at is not None
    assert asset.original_purged_at is not None
    assert all(location["bucket"] == Bucket.ORIGINALS.value for location in asset.variants.values())
    embeddings = await session.scalar(
        sa.select(sa.func.count())
        .select_from(MediaEmbedding)
        .where(MediaEmbedding.media_id == media_id)
    )
    assert embeddings == 0
    assert not await _objects(Bucket.ORIGINALS, media_id, "ingested/")
    assert not await _objects(Bucket.PUBLIC, media_id)
    assert len(await _objects(Bucket.ORIGINALS, media_id, "derived/message/")) == 2
    assert str(ayse.id) not in image["display_url"]

    # The recipient gets fresh presigned links; an outsider gets nothing.
    theirs = await client.get(
        f"{API}/conversations/{conversation_id}/messages/{sent['id']}", headers=mehmet.headers
    )
    assert theirs.json()["attachment"]["status"] == "ready"
    async with httpx.AsyncClient(trust_env=False) as http:
        fetched = await http.get(theirs.json()["attachment"]["image"]["display_url"])
    assert fetched.status_code == 200
    assert b"GPS" not in fetched.content


async def test_refused_sends_leave_the_photo_untouched(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet, outsider, nobody = await actors(), await actors(), await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    await set_user_settings(session, nobody.id, messages_from=MessagePermission.EVERYONE)
    nobody_chat = (await open_conversation(client, ayse, nobody))["id"]
    await set_user_settings(session, nobody.id, messages_from=MessagePermission.NOBODY)
    blocked_peer = await actors()
    blocked_chat = await chat(client, session, ayse, blocked_peer)
    await block(session, blocked_peer.id, ayse.id)

    outsider_media = await _media(session, outsider.id)
    stranger = await send(client, outsider, conversation_id, kind="image", media_id=outsider_media)
    assert stranger.status_code == 404
    media_id = await _media(session, ayse.id)
    for target in (blocked_chat, nobody_chat):
        refused = await send(client, ayse, target, kind="image", media_id=media_id)
        assert refused.status_code == 403, refused.text
    for untouched in (outsider_media, media_id):
        asset = await _asset(session, untouched)
        assert asset.status is MediaStatus.UPLOADED
        assert asset.attached_at is None
    for untouched in (outsider_media, media_id):
        assert not await _objects(Bucket.ORIGINALS, untouched, "derived/")
        assert not await _objects(Bucket.PUBLIC, untouched)


async def test_a_reused_photo_is_409_before_any_processing(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet, other = await actors(), await actors(), await actors()
    first_chat = await chat(client, session, ayse, mehmet)
    second_chat = await chat(client, session, ayse, other)
    media_id = await _media(session, ayse.id)
    assert (
        await send(client, ayse, first_chat, kind="image", media_id=media_id)
    ).status_code == 201
    variants_before = (await _asset(session, media_id)).variants
    again = await send(client, ayse, second_chat, kind="image", media_id=media_id)
    assert again.status_code == 409
    assert again.json()["code"] == "media_already_used"
    asset = await _asset(session, media_id)
    assert asset.status is MediaStatus.PROCESSED
    assert asset.variants == variants_before


async def test_an_undecodable_file_is_422_invalid_image_and_discarded(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    media_id = await create_uploaded_media(
        session, owner_id=ayse.id, purpose=MediaPurpose.MESSAGE, data=b"not an image at all"
    )
    response = await send(client, ayse, conversation_id, kind="image", media_id=media_id)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_image"
    assert (await _asset(session, media_id)).status is MediaStatus.DELETED
    assert (await session.scalar(sa.select(sa.func.count()).select_from(DirectMessage))) == 0


@pytest.mark.usefixtures("flush_redis")
@pytest.mark.parametrize(
    ("rules", "status", "code", "discarded"),
    [
        ({"image_rules": [REJECT_ALL_IMAGES]}, 422, "content_rejected", True),
        ({"text_rules": [REJECT_ALL_TEXT]}, 422, "content_rejected", True),
        ({"image_rules": [UNAVAILABLE_IMAGES]}, 503, "moderation_unavailable", False),
    ],
)
async def test_moderation_of_photo_messages(
    api_settings: Settings,
    session: AsyncSession,
    *,
    rules: dict[str, list[str]],
    status: int,
    code: str,
    discarded: bool,
) -> None:
    from tests.factories.auth import create_user  # noqa: PLC0415

    settings = with_moderation(api_settings, **rules)
    async with running_app(settings) as (_, http):
        ayse = await create_user(session)
        mehmet = await create_user(session)
        for user in (ayse, mehmet):
            await set_user_settings(session, user.id, messages_from=MessagePermission.EVERYONE)
        headers = {"Authorization": f"Bearer {issue_token(settings, ayse)}"}
        opened = await http.post(
            f"{API}/conversations", json={"user_id": str(mehmet.id)}, headers=headers
        )
        media_id = await _media(session, ayse.id)
        response = await http.post(
            f"{API}/conversations/{opened.json()['id']}/messages",
            json={
                "client_message_id": str(uuid.uuid4()),
                "kind": "image",
                "media_id": str(media_id),
                "body": "Aciklama",
            },
            headers=headers,
        )
        assert response.status_code == status, response.text
        assert response.json()["code"] == code
        if status == 503:
            assert response.headers["retry-after"] == "30"
        asset = await _asset(session, media_id)
        assert (asset.status is MediaStatus.DELETED) is discarded
        assert asset.attached_at is None
        assert not await _objects(Bucket.PUBLIC, media_id)
        assert (await session.scalar(sa.select(sa.func.count()).select_from(DirectMessage))) == 0


@pytest.mark.usefixtures("flush_redis")
async def test_text_moderation_rejects_and_fails_open(
    api_settings: Settings, session: AsyncSession
) -> None:
    from tests.factories.auth import create_user  # noqa: PLC0415

    for rules, expected in (([REJECT_ALL_TEXT], 422), ([UNAVAILABLE_TEXT], 201)):
        settings = with_moderation(api_settings, text_rules=rules)
        async with running_app(settings) as (_, http):
            ayse = await create_user(session)
            mehmet = await create_user(session)
            for user in (ayse, mehmet):
                await set_user_settings(session, user.id, messages_from=MessagePermission.EVERYONE)
            headers = {"Authorization": f"Bearer {issue_token(settings, ayse)}"}
            opened = await http.post(
                f"{API}/conversations", json={"user_id": str(mehmet.id)}, headers=headers
            )
            response = await http.post(
                f"{API}/conversations/{opened.json()['id']}/messages",
                json={"client_message_id": str(uuid.uuid4()), "kind": "text", "body": "Selam"},
                headers=headers,
            )
            assert response.status_code == expected, response.text
            if expected == 422:
                assert response.json()["code"] == "content_rejected"
                assert response.json()["rule"] == "reject_all_text"


def _send_together(monkeypatch: pytest.MonkeyPatch, parties: int = 2) -> None:
    """Hold every ``service.send_message`` until ``parties`` sends reached it (both
    passed the pre-checks and processed the photo before either writes)."""
    import asyncio  # noqa: PLC0415

    from app.modules.messages import service as messages_service  # noqa: PLC0415

    barrier = asyncio.Barrier(parties)
    original = messages_service.send_message

    async def together(*args: object, **kwargs: object) -> object:
        await asyncio.wait_for(barrier.wait(), timeout=10)
        return await original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(messages_service, "send_message", together)


async def test_one_photo_raced_into_two_conversations_is_sent_once(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The loser meets ``uq_direct_messages_media_id``: 409 ``media_already_used``, and the
    photo the winner attached is not discarded."""
    import asyncio  # noqa: PLC0415

    ayse, mehmet, other = await actors(), await actors(), await actors()
    first_chat = await chat(client, session, ayse, mehmet)
    second_chat = await chat(client, session, ayse, other)
    media_id = await _media(session, ayse.id)
    _send_together(monkeypatch)

    responses = await asyncio.gather(
        send(client, ayse, first_chat, kind="image", media_id=media_id),
        send(client, ayse, second_chat, kind="image", media_id=media_id),
    )

    assert sorted(response.status_code for response in responses) == [201, 409]
    (loser,) = [response for response in responses if response.status_code == 409]
    assert loser.json()["code"] == "media_already_used"
    asset = await _asset(session, media_id)
    assert asset.status is MediaStatus.PROCESSED
    assert asset.attached_at is not None
    stored = await session.scalar(
        sa.select(sa.func.count())
        .select_from(DirectMessage)
        .where(DirectMessage.media_id == media_id)
    )
    await session.commit()
    assert stored == 1
    assert len(await _objects(Bucket.ORIGINALS, media_id, "derived/message/")) == 2


async def test_a_block_committed_while_the_send_waits_refuses_it_and_discards_the_photo(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The transaction re-checks who may message whom: a block that landed after the
    pre-checks answers 403 and discards the request's photo (nothing references it)."""
    from app.modules.messages import service as messages_service  # noqa: PLC0415

    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    media_id = await _media(session, ayse.id)
    original = messages_service.send_message

    async def blocked_meanwhile(*args: object, **kwargs: object) -> object:
        await block(session, mehmet.id, ayse.id)
        return await original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(messages_service, "send_message", blocked_meanwhile)

    refused = await send(client, ayse, conversation_id, kind="image", media_id=media_id)

    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "messaging_not_allowed"
    asset = await _asset(session, media_id)
    assert asset.status is MediaStatus.DELETED
    assert asset.attached_at is None
    stored = await session.scalar(
        sa.select(sa.func.count())
        .select_from(DirectMessage)
        .where(DirectMessage.conversation_id == uuid.UUID(conversation_id))
    )
    await session.commit()
    assert stored == 0
