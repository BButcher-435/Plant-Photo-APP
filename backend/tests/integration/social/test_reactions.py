"""Likes, bookmarks, species cards and the saved-items list (contract 7.4, 15.6, D22)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.social.models import Post
from app.modules.species.models import Species
from tests.factories.auth import create_user
from tests.factories.social import block
from tests.factories.species import create_species
from tests.integration.social.helpers import API, create_note, events_of, headers

pytestmark = pytest.mark.usefixtures("counters_consistent")


async def _counts(session: AsyncSession, post_id: str) -> tuple[int, int]:
    row = (
        await session.execute(
            sa.select(Post.like_count, Post.bookmark_count).where(Post.id == uuid.UUID(post_id))
        )
    ).one()
    await session.commit()
    return int(row[0]), int(row[1])


async def _like(client: httpx.AsyncClient, settings: Settings, user: User, post_id: str) -> Any:
    return await client.put(f"{API}/posts/{post_id}/like", headers=headers(settings, user))


async def test_likes_are_idempotent_and_notify_once(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    liker = await create_user(session, settings=api_settings.security)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]

    first = await _like(client, api_settings, liker, post_id)
    second = await _like(client, api_settings, liker, post_id)

    assert first.json() == {"liked": True, "like_count": 1}
    assert second.json() == {"liked": True, "like_count": 1}
    shown = await client.get(f"{API}/posts/{post_id}", headers=headers(api_settings, liker))
    assert shown.json()["post"]["liked_by_me"] is True
    assert shown.json()["post"]["like_count"] == 1
    unliked = await client.delete(
        f"{API}/posts/{post_id}/like", headers=headers(api_settings, liker)
    )
    assert unliked.status_code == 204
    assert unliked.content == b""
    assert await _counts(session, post_id) == (0, 0)
    likes = await events_of(session, "post.liked")
    assert likes == [{"post_id": post_id, "author_id": str(author.id), "user_id": str(liker.id)}]


async def test_twenty_concurrent_likes_give_exact_counts(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    likers = [await create_user(session, settings=api_settings.security) for _ in range(20)]
    post_id = (await create_note(client, api_settings, author))["post"]["id"]

    responses = await asyncio.gather(
        *(_like(client, api_settings, user, post_id) for user in likers)
    )

    assert all(response.status_code == 200 for response in responses)
    assert sorted(response.json()["like_count"] for response in responses) == list(range(1, 21))
    assert await _counts(session, post_id) == (20, 0)
    await asyncio.gather(
        *(
            client.delete(f"{API}/posts/{post_id}/like", headers=headers(api_settings, user))
            for user in likers[:7]
        )
    )
    assert await _counts(session, post_id) == (13, 0)


async def test_reactions_need_an_interactable_post(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    stranger = await create_user(session, settings=api_settings.security)
    hidden = (await create_note(client, api_settings, author, visibility="followers"))["post"]["id"]

    for path in (f"{API}/posts/{hidden}/like", f"{API}/posts/{hidden}/bookmark"):
        refused = await client.put(path, headers=headers(api_settings, stranger))
        assert (refused.status_code, refused.json()["code"]) == (404, "post_not_found")
    unknown = await client.put(
        f"{API}/posts/{uuid.uuid4()}/like", headers=headers(api_settings, stranger)
    )
    assert unknown.status_code == 404
    anonymous = await client.put(f"{API}/posts/{hidden}/like")
    assert anonymous.status_code == 401


async def test_removing_a_reaction_always_answers_204(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    viewer = await create_user(session, settings=api_settings.security)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    assert (await _like(client, api_settings, viewer, post_id)).status_code == 200
    saved = await client.put(
        f"{API}/posts/{post_id}/bookmark", headers=headers(api_settings, viewer)
    )
    assert saved.json() == {"bookmarked": True, "bookmark_count": 1}
    # The post becomes invisible to the viewer (a block): cleanup still works.
    await block(session, author.id, viewer.id)

    paths = [
        f"{API}/posts/{post_id}/like",
        f"{API}/posts/{post_id}/bookmark",
        f"{API}/posts/{uuid.uuid4()}/like",
        f"{API}/posts/{uuid.uuid4()}/bookmark",
        f"{API}/species/{uuid.uuid4()}/bookmark",
    ]
    for path in paths:
        response = await client.delete(path, headers=headers(api_settings, viewer))
        assert (response.status_code, response.content) == (204, b""), path

    assert await _counts(session, post_id) == (0, 0)


async def test_bookmarks_count_and_show_the_viewers_state(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    viewer = await create_user(session, settings=api_settings.security)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]

    for _ in range(2):
        response = await client.put(
            f"{API}/posts/{post_id}/bookmark", headers=headers(api_settings, viewer)
        )
        assert response.json() == {"bookmarked": True, "bookmark_count": 1}

    shown = await client.get(f"{API}/posts/{post_id}", headers=headers(api_settings, viewer))
    assert shown.json()["post"]["bookmarked_by_me"] is True
    assert shown.json()["post"]["liked_by_me"] is False
    other = await client.get(f"{API}/posts/{post_id}", headers=headers(api_settings, author))
    assert other.json()["post"]["bookmarked_by_me"] is False


async def test_species_cards_are_saved_for_active_species_only(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    viewer = await create_user(session, settings=api_settings.security)
    species = await create_species(session)
    inactive = await create_species(session, scientific_name="Quercus coccifera")
    await session.execute(
        sa.update(Species).where(Species.id == inactive.id).values(is_active=False)
    )
    await session.commit()

    async def call(method: str, species_id: uuid.UUID) -> httpx.Response:
        return await client.request(
            method, f"{API}/species/{species_id}/bookmark", headers=headers(api_settings, viewer)
        )

    assert (await call("GET", species.id)).json() == {"bookmarked": False}
    assert (await call("PUT", species.id)).json() == {"bookmarked": True}
    assert (await call("PUT", species.id)).json() == {"bookmarked": True}
    assert (await call("GET", species.id)).json() == {"bookmarked": True}
    refused = await call("PUT", inactive.id)
    assert (refused.status_code, refused.json()["code"]) == (404, "species_not_found")
    assert (await call("PUT", uuid.uuid4())).status_code == 404
    assert (await call("DELETE", species.id)).status_code == 204
    assert (await call("GET", species.id)).json() == {"bookmarked": False}


# --- Saved items ----------------------------------------------------------------------------


async def test_saved_items_are_one_newest_first_list_with_placeholders(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    frozen_author = await create_user(session, settings=api_settings.security)
    viewer = await create_user(session, settings=api_settings.security)
    species = await create_species(session)
    gone_species = await create_species(session, scientific_name="Abies cilicica")
    kept = (await create_note(client, api_settings, author))["post"]["id"]
    deleted = (await create_note(client, api_settings, author, body="Silinecek not"))["post"]["id"]
    frozen = (await create_note(client, api_settings, frozen_author))["post"]["id"]
    for post_id in (kept, deleted, frozen):
        response = await client.put(
            f"{API}/posts/{post_id}/bookmark", headers=headers(api_settings, viewer)
        )
        assert response.status_code == 200
    for species_id in (species.id, gone_species.id):
        response = await client.put(
            f"{API}/species/{species_id}/bookmark", headers=headers(api_settings, viewer)
        )
        assert response.status_code == 200
    assert (
        await client.delete(f"{API}/posts/{deleted}", headers=headers(api_settings, author))
    ).status_code == 204
    await session.execute(
        sa.update(User).where(User.id == frozen_author.id).values(status=UserStatus.FROZEN)
    )
    await session.execute(
        sa.update(Species).where(Species.id == gone_species.id).values(is_active=False)
    )
    await session.commit()

    response = await client.get(f"{API}/me/saved", headers=headers(api_settings, viewer))

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    items = response.json()["items"]
    assert [item["kind"] for item in items] == ["species", "species", "post", "post", "post"]
    by_target = {
        (item["post"] or {}).get("post", {}).get("id") or (item["species"] or {}).get("id"): item
        for item in items
        if item["available"]
    }
    assert set(by_target) == {kept, str(species.id)}
    assert by_target[str(species.id)]["species"]["scientific_name"] == species.scientific_name
    placeholders = [item for item in items if not item["available"]]
    assert len(placeholders) == 3
    assert all(item["post"] is None and item["species"] is None for item in placeholders)

    only_species = await client.get(
        f"{API}/me/saved", params={"kind": "species"}, headers=headers(api_settings, viewer)
    )
    assert [item["kind"] for item in only_species.json()["items"]] == ["species", "species"]


async def test_saved_items_page_with_a_stable_keyset(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    viewer = await create_user(session, settings=api_settings.security)
    post_ids = [
        (await create_note(client, api_settings, author, body=f"Not numarasi {name}"))["post"]["id"]
        for name in ("bir", "iki", "dort", "bes", "alti")
    ]
    for post_id in post_ids:
        await client.put(f"{API}/posts/{post_id}/bookmark", headers=headers(api_settings, viewer))

    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = await client.get(
            f"{API}/me/saved", params=params, headers=headers(api_settings, viewer)
        )
        seen.extend(item["post"]["post"]["id"] for item in page.json()["items"])
        cursor = page.json()["next_cursor"]
        if cursor is None:
            break

    assert seen == post_ids[::-1]


async def test_a_saved_item_is_removed_by_its_owner_only(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    viewer = await create_user(session, settings=api_settings.security)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    await client.put(f"{API}/posts/{post_id}/bookmark", headers=headers(api_settings, viewer))
    saved = await client.get(f"{API}/me/saved", headers=headers(api_settings, viewer))
    bookmark_id = saved.json()["items"][0]["id"]

    foreign = await client.delete(
        f"{API}/me/saved/{bookmark_id}", headers=headers(api_settings, author)
    )
    own = await client.delete(
        f"{API}/me/saved/{bookmark_id}", headers=headers(api_settings, viewer)
    )
    again = await client.delete(
        f"{API}/me/saved/{bookmark_id}", headers=headers(api_settings, viewer)
    )

    assert (foreign.status_code, foreign.json()["code"]) == (404, "bookmark_not_found")
    assert own.status_code == 204
    assert own.headers["cache-control"] == "no-store"
    assert again.status_code == 404
    assert await _counts(session, post_id) == (0, 0)
