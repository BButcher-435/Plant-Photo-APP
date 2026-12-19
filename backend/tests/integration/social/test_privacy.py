"""No social response leaks personal data or a raw location (contract 12.3, 15.13).

One world with every kind of social content (a share post of a generalised
observation, a note, a photo post whose upload carried GPS EXIF, comments, a
follow request, a block, saved items) and every social read and write
response checked with :mod:`tests.privacy`: no e-mail, password hash or token
hash, no raw coordinate, altitude, EXIF field or original object key.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.auth.models import User
from app.modules.media.enums import MediaPurpose
from app.modules.settings.enums import ProfileVisibility
from tests.factories.auth import create_user
from tests.factories.feed import create_observation_post
from tests.factories.media import create_uploaded_media, image_bytes
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.settings import set_user_settings
from tests.factories.species import create_species
from tests.integration.social.helpers import (
    API,
    create_comment,
    create_note,
    create_photo_post,
    headers,
    recount_profiles,
)
from tests.privacy import assert_no_personal_data, assert_no_raw_location

pytestmark = pytest.mark.usefixtures("counters_consistent")

GPS = (SPIL_LATITUDE, SPIL_LONGITUDE, SPIL_ALTITUDE_M)


@dataclass
class World:
    author: User
    follower: User
    private: User
    blocked: User
    emails: list[str]
    share_id: uuid.UUID
    species_id: uuid.UUID
    note_id: str
    photo_id: str
    comment_id: str


def _check(response: httpx.Response, world: World) -> Any:
    assert response.is_success, response.text
    if response.status_code == 204:
        return None
    document = response.json()
    assert_no_personal_data(document, emails=world.emails)
    assert_no_raw_location(
        document, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )
    return document


@pytest.fixture
async def world(client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings) -> World:
    author, follower, private, blocked = [
        await create_user(session, settings=api_settings.security) for _ in range(4)
    ]
    await set_user_settings(session, private.id, profile_visibility=ProfileVisibility.PRIVATE)
    species = await create_species(session)
    shared = await create_observation_post(
        session, author_id=author.id, species_id=species.id, is_location_sensitive=True
    )
    await recount_profiles(session)
    emails = [user.email for user in (author, follower, private, blocked) if user.email]

    auth = headers(api_settings, follower)
    assert (await client.put(f"{API}/users/{author.id}/follow", headers=auth)).is_success
    assert (await client.put(f"{API}/users/{private.id}/follow", headers=auth)).is_success
    author_auth = headers(api_settings, author)
    assert (await client.put(f"{API}/users/{blocked.id}/block", headers=author_auth)).is_success
    note = await create_note(client, api_settings, author)
    media_id = await create_uploaded_media(
        session, owner_id=author.id, purpose=MediaPurpose.POST, data=image_bytes(3, gps=GPS)
    )
    photo = (await create_photo_post(client, api_settings, author, [media_id])).json()
    comment = await create_comment(client, api_settings, follower, note["post"]["id"])
    return World(
        author=author,
        follower=follower,
        private=private,
        blocked=blocked,
        emails=emails,
        share_id=shared.post_id,
        species_id=species.id,
        note_id=note["post"]["id"],
        photo_id=photo["post"]["id"],
        comment_id=comment["id"],
    )


async def test_write_responses_hold_no_personal_data(
    client: httpx.AsyncClient, api_settings: Settings, world: World
) -> None:
    auth = headers(api_settings, world.follower)
    author_auth = headers(api_settings, world.author)
    share = world.share_id
    responses = [
        await client.put(f"{API}/posts/{share}/like", headers=auth),
        await client.put(f"{API}/posts/{share}/bookmark", headers=auth),
        await client.put(f"{API}/species/{world.species_id}/bookmark", headers=auth),
        await client.post(
            f"{API}/posts/{share}/comments", json={"body": "Ne güzel bir tür"}, headers=auth
        ),
        await client.post(
            f"{API}/posts/{world.note_id}/comments",
            json={"body": "Teşekkürler", "parent_id": world.comment_id},
            headers=author_auth,
        ),
        await client.patch(
            f"{API}/posts/{world.photo_id}", json={"body": "Yeni alt yazi"}, headers=author_auth
        ),
        await client.patch(
            f"{API}/posts/{share}", json={"body": "Gözlem notu"}, headers=author_auth
        ),
        await client.put(f"{API}/users/{world.author.id}/follow", headers=auth),
    ]
    for response in responses:
        _check(response, world)


@pytest.mark.parametrize("viewer", ["anonymous", "follower", "author"])
async def test_read_responses_hold_no_personal_data(
    client: httpx.AsyncClient, api_settings: Settings, world: World, viewer: str
) -> None:
    user = {"anonymous": None, "follower": world.follower, "author": world.author}[viewer]
    auth = headers(api_settings, user)
    author_id = world.author.id
    paths = [
        f"/posts/{world.share_id}",
        f"/posts/{world.note_id}",
        f"/posts/{world.photo_id}",
        f"/users/{author_id}",
        f"/users/{author_id}/posts",
        f"/users/{author_id}/followers",
        f"/users/{author_id}/following",
        f"/users/{world.follower.id}/following",
        f"/posts/{world.note_id}/comments",
        f"/comments/{world.comment_id}/replies",
    ]
    for path in paths:
        _check(await client.get(f"{API}{path}", headers=auth), world)

    photo = _check(await client.get(f"{API}/posts/{world.photo_id}", headers=auth), world)
    assert len(photo["media"]) == 1
    shared = _check(await client.get(f"{API}/posts/{world.share_id}", headers=auth), world)
    location = shared["observation"]["location"]
    assert location["visibility"] == "generalized"


async def test_own_lists_hold_no_personal_data(
    client: httpx.AsyncClient, api_settings: Settings, world: World
) -> None:
    follower = headers(api_settings, world.follower)
    assert (await client.put(f"{API}/posts/{world.share_id}/bookmark", headers=follower)).is_success
    assert (
        await client.put(f"{API}/species/{world.species_id}/bookmark", headers=follower)
    ).is_success
    checks = [
        (world.follower, "/me/saved"),
        (world.follower, f"/species/{world.species_id}/bookmark"),
        (world.private, "/me/follow-requests"),
        (world.author, "/me/blocks"),
    ]
    for user, path in checks:
        document = _check(
            await client.get(f"{API}{path}", headers=headers(api_settings, user)), world
        )
        assert document
    saved = _check(await client.get(f"{API}/me/saved", headers=follower), world)
    assert {item["kind"] for item in saved["items"]} == {"post", "species"}
