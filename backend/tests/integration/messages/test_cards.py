"""Observation cards are decided for every viewer at every read (decision D38, 15.8)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility
from app.modules.auth.enums import UserStatus
from app.modules.media.enums import MediaPurpose
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from app.modules.settings.enums import ProfileVisibility
from tests.factories.media import create_processed_media
from tests.factories.observations import (
    SPIL_ALTITUDE_M,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
    create_observation,
)
from tests.factories.settings import set_user_settings
from tests.factories.social import block, follow
from tests.factories.species import create_species
from tests.integration.messages.conftest import (
    API,
    Actor,
    ActorFactory,
    chat,
    send,
    set_status,
)
from tests.privacy import assert_no_raw_location

UNAVAILABLE = {"status": "unavailable", "image": None, "observation": None}


async def _card(
    client: httpx.AsyncClient, actor: Actor, conversation_id: str, message_id: str
) -> dict[str, Any]:
    response = await client.get(
        f"{API}/conversations/{conversation_id}/messages/{message_id}", headers=actor.headers
    )
    assert response.status_code == 200, response.text
    attachment: dict[str, Any] = response.json()["attachment"]
    return attachment


async def _observation(
    session: AsyncSession, owner: Actor, *, visibility: ContentVisibility = ContentVisibility.PUBLIC
) -> Observation:
    species = await create_species(session, common_name_tr="Kizilcam")
    processed = await create_processed_media(
        session,
        owner_id=owner.id,
        purpose=MediaPurpose.OBSERVATION,
        seed=11,
        visibility=visibility,
    )
    return await create_observation(
        session,
        user_id=owner.id,
        media_id=processed.media_id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        visibility=visibility,
    )


async def _update(session: AsyncSession, observation_id: uuid.UUID, **values: Any) -> None:
    await session.execute(
        sa.update(Observation).where(Observation.id == observation_id).values(**values)
    )
    await session.commit()


async def _share(
    client: httpx.AsyncClient, sender: Actor, conversation_id: str, observation_id: uuid.UUID
) -> str:
    response = await send(
        client, sender, conversation_id, kind="observation_card", observation_id=observation_id
    )
    assert response.status_code == 201, response.text
    message_id: str = response.json()["id"]
    return message_id


async def test_a_card_shows_only_the_public_representation_and_owner_free_urls(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet, observer = await actors(), await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    observation = await _observation(session, observer)
    message_id = await _share(client, ayse, conversation_id, observation.id)
    for viewer in (ayse, mehmet):
        card = await _card(client, viewer, conversation_id, message_id)
        assert card["status"] == "ready"
        shown = card["observation"]
        assert shown["species"]["common_name_tr"] == "Kizilcam"
        # The default test point is location-sensitive: a generalized cell centre.
        assert shown["location"]["visibility"] == "generalized"
        assert shown["location"]["cell"] is not None
        assert shown["observer"]["id"] == str(observer.id)
        assert shown["media"]["display_url"]
        assert str(observer.id) not in shown["media"]["display_url"]
        assert_no_raw_location(
            card, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
        )


async def test_followers_only_observations_follow_the_viewers_follow_edge(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet, observer = await actors(), await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    await follow(session, ayse.id, observer.id)
    observation = await _observation(session, observer, visibility=ContentVisibility.FOLLOWERS)
    message_id = await _share(client, ayse, conversation_id, observation.id)
    assert (await _card(client, ayse, conversation_id, message_id))["status"] == "ready"
    assert await _card(client, mehmet, conversation_id, message_id) == UNAVAILABLE
    await follow(session, mehmet.id, observer.id)
    assert (await _card(client, mehmet, conversation_id, message_id))["status"] == "ready"
    # A frozen observer's followers-only observation is hidden from everyone but the owner.
    await set_status(session, observer.user, UserStatus.FROZEN)
    assert await _card(client, ayse, conversation_id, message_id) == UNAVAILABLE


async def test_a_private_profiles_observer_is_shown_only_to_accepted_followers(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet, observer = await actors(), await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    await set_user_settings(session, observer.id, profile_visibility=ProfileVisibility.PRIVATE)
    observation = await _observation(session, observer)
    message_id = await _share(client, ayse, conversation_id, observation.id)
    for viewer in (ayse, mehmet):
        card = await _card(client, viewer, conversation_id, message_id)
        assert card["status"] == "ready"
        assert card["observation"]["observer"] is None
    await follow(session, mehmet.id, observer.id)
    card = await _card(client, mehmet, conversation_id, message_id)
    assert card["observation"]["observer"]["id"] == str(observer.id)
    assert (await _card(client, ayse, conversation_id, message_id))["observation"][
        "observer"
    ] is None


async def test_blocks_freezes_deletion_privacy_and_revocation_take_effect_at_read(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet, observer = await actors(), await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    observation = await _observation(session, observer)
    message_id = await _share(client, ayse, conversation_id, observation.id)

    await block(session, observer.id, mehmet.id)
    assert await _card(client, mehmet, conversation_id, message_id) == UNAVAILABLE
    assert (await _card(client, ayse, conversation_id, message_id))["status"] == "ready"

    # A frozen observer's public observation stays readable, without the observer.
    await set_status(session, observer.user, UserStatus.FROZEN)
    card = await _card(client, ayse, conversation_id, message_id)
    assert card["status"] == "ready"
    assert card["observation"]["observer"] is None
    await set_status(session, observer.user, UserStatus.ACTIVE)

    await _update(session, observation.id, visibility=ContentVisibility.PRIVATE)
    assert await _card(client, ayse, conversation_id, message_id) == UNAVAILABLE
    await _update(session, observation.id, visibility=ContentVisibility.PUBLIC)
    assert (await _card(client, ayse, conversation_id, message_id))["status"] == "ready"

    await _update(session, observation.id, status=ObservationStatus.EXPERT_REVIEW)
    assert await _card(client, ayse, conversation_id, message_id) == UNAVAILABLE
    await _update(session, observation.id, status=ObservationStatus.VERIFIED)

    await _update(session, observation.id, deleted_at=sa.func.now())
    assert await _card(client, ayse, conversation_id, message_id) == UNAVAILABLE
