"""Pages cost a fixed number of SQL statements whatever their size; no e-mail leaks."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import db
from app.modules.media.enums import MediaPurpose
from app.modules.observations.enums import ObservationStatus
from tests.factories.media import create_uploaded_media
from tests.factories.observations import create_observation
from tests.factories.species import create_species
from tests.integration.messages.conftest import (
    API,
    Actor,
    ActorFactory,
    chat,
    send,
    send_text,
)
from tests.privacy import assert_no_personal_data


@contextlib.contextmanager
def counted_statements() -> Iterator[list[str]]:
    statements: list[str] = []

    def record(*args: Any) -> None:
        statements.append(str(args[2]))

    engine = db.engine.sync_engine
    sa.event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        sa.event.remove(engine, "before_cursor_execute", record)


async def _mixed_history(
    client: httpx.AsyncClient, session: AsyncSession, sender: Actor, conversation_id: str, n: int
) -> None:
    species = await create_species(session)
    for index in range(n):
        observation = await create_observation(
            session, user_id=sender.id, status=ObservationStatus.VERIFIED, species_id=species.id
        )
        media_id = await create_uploaded_media(
            session, owner_id=sender.id, purpose=MediaPurpose.MESSAGE
        )
        await send_text(client, sender, conversation_id, f"Metin {index}")
        assert (
            await send(client, sender, conversation_id, kind="image", media_id=media_id)
        ).status_code == 201
        assert (
            await send(
                client,
                sender,
                conversation_id,
                kind="observation_card",
                observation_id=observation.id,
            )
        ).status_code == 201


async def _statements_of(client: httpx.AsyncClient, url: str, actor: Actor) -> int:
    with counted_statements() as statements:
        response = await client.get(url, headers=actor.headers)
        assert response.status_code == 200, response.text
    return len(statements)


async def test_history_inbox_and_sync_pages_do_not_grow_with_their_size(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    small_chat = await chat(client, session, ayse, mehmet)
    await _mixed_history(client, session, ayse, small_chat, 1)
    small = await _statements_of(client, f"{API}/conversations/{small_chat}/messages", ayse)
    large_chat = await chat(client, session, ayse, await actors())
    await _mixed_history(client, session, ayse, large_chat, 6)
    # Two conversations, both ending with an observation card.
    inbox_small = await _statements_of(client, f"{API}/conversations?limit=50", ayse)
    others = [await actors() for _ in range(5)]
    for other in others:
        conversation_id = await chat(client, session, other, ayse)
        await send_text(client, other, conversation_id, "Selam")
    large = await _statements_of(client, f"{API}/conversations/{large_chat}/messages", ayse)
    assert large == small
    inbox_large = await _statements_of(client, f"{API}/conversations?limit=50", ayse)
    assert inbox_large == inbox_small

    bootstrap = (await client.get(f"{API}/sync", headers=ayse.headers)).json()["cursor"]
    for other in others:
        await send_text(client, ayse, (await chat(client, session, ayse, other)), "Tekrar")
    # Each reply also reads the other's greeting: a page holds message and read items, so the
    # small page is one of each.
    sync_small = await _statements_of(client, f"{API}/sync?cursor={bootstrap}&limit=2", ayse)
    sync_large = await _statements_of(client, f"{API}/sync?cursor={bootstrap}&limit=100", ayse)
    assert sync_large <= sync_small + 2

    emails = [actor.user.email for actor in (ayse, mehmet, *others) if actor.user.email]
    for url in (f"{API}/conversations", f"{API}/conversations/{large_chat}/messages"):
        body = (await client.get(url, headers=ayse.headers)).json()
        assert_no_personal_data(body, emails=emails, strings=())


async def test_a_text_send_reads_the_send_rule_once_under_the_lock(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    """A text has no image work to spare: membership and the send rule are read by the
    locked steps of section 8.5 only (a photo is also checked before its processing)."""
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    media_id = await create_uploaded_media(session, owner_id=ayse.id, purpose=MediaPurpose.MESSAGE)

    with counted_statements() as text_statements:
        await send_text(client, ayse, conversation_id)
    with counted_statements() as photo_statements:
        response = await send(client, ayse, conversation_id, kind="image", media_id=media_id)
        assert response.status_code == 201, response.text

    def positions(statements: list[str], marker: str) -> list[int]:
        return [index for index, statement in enumerate(statements) if marker in statement]

    text_locks = positions(text_statements, "FOR NO KEY UPDATE")
    text_rules = positions(text_statements, "FROM user_blocks")
    assert len(text_locks) == 1
    assert len(text_rules) == 1
    assert text_locks[0] < text_rules[0]
    photo_locks = positions(photo_statements, "FOR NO KEY UPDATE")
    photo_rules = positions(photo_statements, "FROM user_blocks")
    assert len(photo_locks) == 1
    assert len(photo_rules) == 2
    assert photo_rules[0] < photo_locks[0] < photo_rules[1]
