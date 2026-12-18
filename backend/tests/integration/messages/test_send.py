"""Sending: combinations, idempotent replays, conflicts, observation cards and ordering."""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility
from app.modules.media.enums import MediaPurpose
from app.modules.messages.models import DirectMessage, DmConversation, DmParticipant
from app.modules.observations.enums import ObservationStatus
from tests.factories.media import create_uploaded_media
from tests.factories.observations import create_observation
from tests.factories.species import create_species
from tests.integration.messages.conftest import API, ActorFactory, chat, send, send_text


def _code(response: httpx.Response) -> str:
    code: str = response.json()["code"]
    return code


@pytest.mark.parametrize(
    ("kind", "fields"),
    [
        ("text", {}),
        ("text", {"body": "   \n  "}),
        ("text", {"body": "Selam", "observation_id": str(uuid.uuid4())}),
        ("text", {"body": "Selam", "media_id": str(uuid.uuid4())}),
        ("image", {}),
        ("image", {"body": "Bak", "observation_id": str(uuid.uuid4())}),
        ("image", {"media_id": str(uuid.uuid4()), "observation_id": str(uuid.uuid4())}),
        ("observation_card", {}),
        ("observation_card", {"observation_id": str(uuid.uuid4()), "media_id": str(uuid.uuid4())}),
    ],
)
async def test_invalid_combinations_are_422_invalid_message(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    kind: str,
    fields: dict[str, str],
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    response = await client.post(
        f"{API}/conversations/{conversation_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "kind": kind, **fields},
        headers=ayse.headers,
    )
    assert response.status_code == 422, response.text
    assert _code(response) == "invalid_message"


async def test_unknown_fields_control_characters_and_overlong_bodies_are_rejected(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    base = {"client_message_id": str(uuid.uuid4()), "kind": "text"}
    url = f"{API}/conversations/{conversation_id}/messages"
    invalid = await client.post(url, json={"kind": "text"}, headers=ayse.headers)
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "request_validation_failed"
    assert invalid.headers["cache-control"] == "private, no-store"
    for body in (
        {**base, "body": "a", "sender_id": str(ayse.id)},
        {**base, "body": "a\u202eb"},
        {**base, "body": "x" * 4001},
        {**base, "body": "bell\u0007"},
    ):
        response = await client.post(url, json=body, headers=ayse.headers)
        assert response.status_code == 422, response.text
    assert (await session.scalar(sa.select(sa.func.count()).select_from(DirectMessage))) == 0


async def test_a_text_message_is_normalised_counted_and_rendered_for_both(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    client_id = uuid.uuid4()
    response = await send(
        client,
        ayse,
        conversation_id,
        body="  Satir bir\r\nSatir iki  ",
        client_message_id=client_id,
    )
    assert response.status_code == 201, response.text
    mine = response.json()
    assert response.headers["cache-control"] == "private, no-store"
    assert mine["body"] == "Satir bir\nSatir iki"
    assert mine["seq"] == 1
    assert mine["is_mine"] is True
    assert mine["client_message_id"] == str(client_id)
    assert mine["attachment"] is None
    assert "sender_id" not in mine

    theirs = (
        await client.get(
            f"{API}/conversations/{conversation_id}/messages/{mine['id']}",
            headers=mehmet.headers,
        )
    ).json()
    assert theirs["is_mine"] is False
    assert theirs["client_message_id"] is None
    conversation = (
        await client.get(f"{API}/conversations/{conversation_id}", headers=mehmet.headers)
    ).json()
    assert conversation["unread_count"] == 1
    assert conversation["last_seq"] == 1
    assert conversation["last_message"]["id"] == mine["id"]
    totals = (await client.get(f"{API}/unread-count", headers=mehmet.headers)).json()
    assert totals == {"conversations": 1, "messages": 1}
    sender_side = (
        await client.get(f"{API}/conversations/{conversation_id}", headers=ayse.headers)
    ).json()
    assert sender_side["unread_count"] == 0
    assert sender_side["last_read_seq"] == 1


async def test_a_replay_answers_the_stored_message_and_counts_nothing(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    client_id = uuid.uuid4()
    first = await send(client, ayse, conversation_id, body="Bir kez", client_message_id=client_id)
    assert first.status_code == 201
    replays = await asyncio.gather(
        *(
            send(client, ayse, conversation_id, body="Bir kez", client_message_id=client_id)
            for _ in range(3)
        )
    )
    for replay in replays:
        assert replay.status_code == 200, replay.text
        assert replay.json()["id"] == first.json()["id"]
    assert (await session.scalar(sa.select(sa.func.count()).select_from(DirectMessage))) == 1
    unread = await session.scalar(
        sa.select(DmParticipant.unread_count).where(DmParticipant.user_id == mehmet.id)
    )
    assert unread == 1

    other = await actors()
    other_conversation = await chat(client, session, ayse, other)
    conflict = await send(
        client, ayse, other_conversation, body="Bir kez", client_message_id=client_id
    )
    assert conflict.status_code == 409
    assert _code(conflict) == "client_message_id_conflict"


async def test_concurrent_first_sends_with_one_client_id_store_one_message(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    client_id = uuid.uuid4()
    responses = await asyncio.gather(
        *(
            send(client, ayse, conversation_id, body="Ayni", client_message_id=client_id)
            for _ in range(5)
        )
    )
    assert sorted(response.status_code for response in responses) == [200, 200, 200, 200, 201]
    assert len({response.json()["id"] for response in responses}) == 1


async def test_non_participants_get_404(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet, outsider = await actors(), await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    message = await send_text(client, ayse, conversation_id)
    response = await send(client, outsider, conversation_id, body="Merhaba")
    assert response.status_code == 404
    assert _code(response) == "conversation_not_found"
    for path in (
        f"{API}/conversations/{conversation_id}",
        f"{API}/conversations/{conversation_id}/messages",
        f"{API}/conversations/{conversation_id}/messages/{message['id']}",
    ):
        response = await client.get(path, headers=outsider.headers)
        assert response.status_code == 404, path
        assert _code(response) == "conversation_not_found"
    unknown = await send(client, ayse, uuid.uuid4(), body="Merhaba")
    assert _code(unknown) == "conversation_not_found"
    missing = await client.get(
        f"{API}/conversations/{conversation_id}/messages/{uuid.uuid4()}", headers=ayse.headers
    )
    assert _code(missing) == "message_not_found"


async def test_sequences_are_gapless_under_concurrent_sends_from_both_users(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    responses = await asyncio.gather(
        *(
            send(client, ayse if index % 2 else mehmet, conversation_id, body=f"Mesaj {index}")
            for index in range(20)
        )
    )
    assert all(response.status_code == 201 for response in responses)
    seqs = sorted(response.json()["seq"] for response in responses)
    assert seqs == list(range(1, 21))
    last_seq = await session.scalar(sa.select(DmConversation.last_seq))
    assert last_seq == 20
    page = (
        await client.get(
            f"{API}/conversations/{conversation_id}/messages",
            params={"limit": 100},
            headers=ayse.headers,
        )
    ).json()
    assert [item["seq"] for item in page["items"]] == list(range(20, 0, -1))


async def test_history_pages_newest_first_with_a_conversation_bound_cursor(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet, other = await actors(), await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    other_conversation = await chat(client, session, ayse, other)
    for index in range(5):
        await send_text(client, ayse, conversation_id, f"Mesaj {index}")
    await send_text(client, ayse, other_conversation, "Baska")
    url = f"{API}/conversations/{conversation_id}/messages"
    first = (await client.get(url, params={"limit": 2}, headers=ayse.headers)).json()
    assert [item["seq"] for item in first["items"]] == [5, 4]
    second = (
        await client.get(
            url, params={"limit": 2, "cursor": first["next_cursor"]}, headers=ayse.headers
        )
    ).json()
    assert [item["seq"] for item in second["items"]] == [3, 2]
    third = (
        await client.get(
            url, params={"limit": 2, "cursor": second["next_cursor"]}, headers=ayse.headers
        )
    ).json()
    assert [item["seq"] for item in third["items"]] == [1]
    assert third["next_cursor"] is None
    foreign = await client.get(
        f"{API}/conversations/{other_conversation}/messages",
        params={"cursor": first["next_cursor"]},
        headers=ayse.headers,
    )
    assert foreign.status_code == 422
    assert _code(foreign) == "invalid_cursor"
    tampered = await client.get(
        url, params={"cursor": first["next_cursor"][:-2] + "AA"}, headers=ayse.headers
    )
    assert _code(tampered) == "invalid_cursor"


async def test_observation_cards_need_an_observation_the_sender_may_see(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet, stranger = await actors(), await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    species = await create_species(session)
    verified = await create_observation(
        session, user_id=stranger.id, status=ObservationStatus.VERIFIED, species_id=species.id
    )
    pending = await create_observation(session, user_id=stranger.id)
    private = await create_observation(
        session,
        user_id=stranger.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        visibility=ContentVisibility.PRIVATE,
    )
    deleted = await create_observation(
        session,
        user_id=stranger.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        deleted=True,
    )
    own_pending = await create_observation(session, user_id=ayse.id)
    for invisible in (pending, private, deleted, uuid.uuid4()):
        observation_id = getattr(invisible, "id", invisible)
        response = await send(
            client, ayse, conversation_id, kind="observation_card", observation_id=observation_id
        )
        assert response.status_code == 404, response.text
        assert _code(response) == "observation_not_found"
    card = await send(
        client,
        ayse,
        conversation_id,
        kind="observation_card",
        observation_id=verified.id,
        body="Su kizilcama bak",
    )
    assert card.status_code == 201, card.text
    attachment = card.json()["attachment"]
    assert attachment["status"] == "ready"
    assert attachment["observation"]["id"] == str(verified.id)
    assert card.json()["body"] == "Su kizilcama bak"
    # The sender's own unverified observation is visible to her and can be shared.
    own = await send(
        client, ayse, conversation_id, kind="observation_card", observation_id=own_pending.id
    )
    assert own.status_code == 201
    # ...but its recipient may not see it: rendered unavailable without an id.
    rendered = (
        await client.get(
            f"{API}/conversations/{conversation_id}/messages/{own.json()['id']}",
            headers=mehmet.headers,
        )
    ).json()
    assert rendered["attachment"] == {"status": "unavailable", "image": None, "observation": None}


async def test_media_of_another_user_or_purpose_is_404_and_reused_media_409(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    foreign = await create_uploaded_media(session, owner_id=mehmet.id, purpose=MediaPurpose.MESSAGE)
    wrong_purpose = await create_uploaded_media(
        session, owner_id=ayse.id, purpose=MediaPurpose.POST
    )
    for media_id in (foreign, wrong_purpose, uuid.uuid4()):
        response = await send(client, ayse, conversation_id, kind="image", media_id=media_id)
        assert response.status_code == 404, response.text
        assert _code(response) == "media_not_found"
    own = await create_uploaded_media(session, owner_id=ayse.id, purpose=MediaPurpose.MESSAGE)
    first = await send(client, ayse, conversation_id, kind="image", media_id=own)
    assert first.status_code == 201, first.text
    again = await send(client, ayse, conversation_id, kind="image", media_id=own)
    assert again.status_code == 409
    assert _code(again) == "media_already_used"


def _send_together(monkeypatch: pytest.MonkeyPatch, parties: int = 2) -> None:
    """Hold every ``service.send_message`` until ``parties`` sends reached it.

    The requests have all passed the replay lookup and the read-only pre-checks
    before any of them writes, so the losers meet the winner's row in the
    unique indexes (the router's race fallback).
    """
    from app.modules.messages import service as messages_service  # noqa: PLC0415

    barrier = asyncio.Barrier(parties)
    original = messages_service.send_message

    async def together(*args: object, **kwargs: object) -> object:
        await asyncio.wait_for(barrier.wait(), timeout=10)
        return await original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(messages_service, "send_message", together)


async def test_racing_first_sends_of_one_client_id_into_two_conversations_conflict(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ayse, mehmet, other = await actors(), await actors(), await actors()
    first_chat = await chat(client, session, ayse, mehmet)
    second_chat = await chat(client, session, ayse, other)
    client_id = uuid.uuid4()
    _send_together(monkeypatch)

    responses = await asyncio.gather(
        send(client, ayse, first_chat, body="Ayni", client_message_id=client_id),
        send(client, ayse, second_chat, body="Ayni", client_message_id=client_id),
    )

    codes = sorted(response.status_code for response in responses)
    assert codes == [201, 409], [response.text for response in responses]
    (loser,) = [response for response in responses if response.status_code == 409]
    assert _code(loser) == "client_message_id_conflict"
    stored = await session.scalar(
        sa.select(sa.func.count())
        .select_from(DirectMessage)
        .where(DirectMessage.client_message_id == client_id)
    )
    assert stored == 1


async def test_racing_first_sends_of_one_client_id_into_one_conversation_replay(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The conversation lock serialises the two sends: the loser finds the winner's
    message inside its own transaction and answers it as a replay."""
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    client_id = uuid.uuid4()
    _send_together(monkeypatch)

    responses = await asyncio.gather(
        *(
            send(client, ayse, conversation_id, body="Ayni", client_message_id=client_id)
            for _ in range(2)
        )
    )

    assert sorted(response.status_code for response in responses) == [200, 201]
    assert len({response.json()["id"] for response in responses}) == 1
