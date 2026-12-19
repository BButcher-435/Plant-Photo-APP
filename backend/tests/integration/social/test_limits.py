"""The per-user write limiters of the social endpoints (contract 3.1, 7.1.4, 15.13).

Every limiter is set to one request per hour: the second write of the same
limiter is 429 ``rate_limited`` with ``Retry-After``, before any database
work (a request for a missing post is limited, not 404; the limited request
wrote nothing: rows and recorded events are unchanged), while another user
is not affected.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.events.models import OutboxEvent
from app.modules.auth.models import User
from app.modules.social.enums import FollowStatus
from app.modules.social.models import Bookmark, Comment, Follow, Like, Post, UserBlock
from tests.factories.auth import create_user
from tests.factories.species import create_species
from tests.integration.social.helpers import API, create_note, headers

pytestmark = pytest.mark.usefixtures("counters_consistent")

LIMITS = ("post", "edit", "comment", "reaction", "follow", "block")


@pytest.fixture
def social_overrides() -> dict[str, Any]:
    once = {"limit": 1, "window_seconds": 3600}
    return {f"{name}_limit": once for name in LIMITS}


def _assert_limited(response: httpx.Response) -> None:
    assert response.status_code == 429, response.text
    assert response.json()["code"] == "rate_limited"
    assert int(response.headers["Retry-After"]) >= 1


async def _count(session: AsyncSession, statement: sa.Select[Any]) -> int:
    value = await session.scalar(sa.select(sa.func.count()).select_from(statement.subquery()))
    await session.commit()
    return int(value or 0)


async def _events(session: AsyncSession) -> int:
    return await _count(session, sa.select(OutboxEvent.id))


@pytest.fixture
async def users(session: AsyncSession, api_settings: Settings) -> tuple[User, User, User]:
    created = [await create_user(session, settings=api_settings.security) for _ in range(3)]
    return created[0], created[1], created[2]


async def test_posting_is_limited(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    users: tuple[User, User, User],
) -> None:
    author, other, _ = users
    await create_note(client, api_settings, author)
    events = await _events(session)

    limited = await client.post(
        f"{API}/posts",
        json={"kind": "note", "body": "Bir not daha"},
        headers=headers(api_settings, author),
    )

    _assert_limited(limited)
    assert await _count(session, sa.select(Post.id).where(Post.author_id == author.id)) == 1
    assert await _events(session) == events
    await create_note(client, api_settings, other)


async def test_editing_and_deleting_share_one_limiter(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    users: tuple[User, User, User],
) -> None:
    author, *_ = users
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    auth = headers(api_settings, author)
    edited = await client.patch(f"{API}/posts/{post_id}", json={"body": "Yeni"}, headers=auth)
    assert edited.status_code == 200, edited.text
    events = await _events(session)

    _assert_limited(await client.delete(f"{API}/posts/{post_id}", headers=auth))
    _assert_limited(
        await client.patch(f"{API}/posts/{post_id}", json={"body": "Son"}, headers=auth)
    )
    _assert_limited(await client.patch(f"{API}/posts/{uuid.uuid4()}", json={}, headers=auth))

    stored = (
        await session.execute(
            sa.select(Post.body, Post.deleted_at).where(Post.id == uuid.UUID(post_id))
        )
    ).one()
    await session.commit()
    assert (stored.body, stored.deleted_at) == ("Yeni", None)
    assert await _events(session) == events


async def test_commenting_is_limited(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    users: tuple[User, User, User],
) -> None:
    author, commenter, _ = users
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    auth = headers(api_settings, commenter)
    url = f"{API}/posts/{post_id}/comments"
    assert (await client.post(url, json={"body": "Harika"}, headers=auth)).status_code == 201
    events = await _events(session)

    _assert_limited(await client.post(url, json={"body": "Tekrar"}, headers=auth))
    _assert_limited(
        await client.post(f"{API}/posts/{uuid.uuid4()}/comments", json={"body": "X"}, headers=auth)
    )

    comments = sa.select(Comment.id).where(Comment.author_id == commenter.id)
    assert await _count(session, comments) == 1
    assert await _events(session) == events


async def test_likes_and_bookmarks_share_the_reaction_limiter(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    users: tuple[User, User, User],
) -> None:
    author, reader, _ = users
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    species = await create_species(session)
    await session.commit()
    auth = headers(api_settings, reader)
    assert (await client.put(f"{API}/posts/{post_id}/like", headers=auth)).status_code == 200
    events = await _events(session)

    _assert_limited(await client.put(f"{API}/posts/{post_id}/bookmark", headers=auth))
    _assert_limited(await client.put(f"{API}/species/{species.id}/bookmark", headers=auth))
    _assert_limited(await client.delete(f"{API}/posts/{post_id}/like", headers=auth))

    assert await _count(session, sa.select(Bookmark.id).where(Bookmark.user_id == reader.id)) == 0
    likes = sa.select(Like.post_id).where(Like.user_id == reader.id)
    assert await _count(session, likes) == 1
    like_count = await session.scalar(
        sa.select(Post.like_count).where(Post.id == uuid.UUID(post_id))
    )
    await session.commit()
    assert like_count == 1
    assert await _events(session) == events


async def test_following_is_limited(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    users: tuple[User, User, User],
) -> None:
    follower, followee, other = users
    auth = headers(api_settings, follower)
    followed = await client.put(f"{API}/users/{followee.id}/follow", headers=auth)
    assert followed.status_code == 200, followed.text
    events = await _events(session)

    _assert_limited(await client.delete(f"{API}/users/{followee.id}/follow", headers=auth))
    _assert_limited(await client.put(f"{API}/users/{other.id}/follow", headers=auth))

    edges = (
        await session.execute(
            sa.select(Follow.followee_id, Follow.status).where(Follow.follower_id == follower.id)
        )
    ).all()
    await session.commit()
    assert [(edge.followee_id, edge.status) for edge in edges] == [
        (followee.id, FollowStatus.ACCEPTED)
    ]
    assert await _events(session) == events
    other_auth = headers(api_settings, other)
    assert (await client.put(f"{API}/users/{followee.id}/follow", headers=other_auth)).is_success


async def test_blocking_is_limited(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    users: tuple[User, User, User],
) -> None:
    blocker, blocked, other = users
    auth = headers(api_settings, blocker)
    assert (await client.put(f"{API}/users/{blocked.id}/block", headers=auth)).status_code == 204

    _assert_limited(await client.delete(f"{API}/users/{blocked.id}/block", headers=auth))
    _assert_limited(await client.put(f"{API}/users/{other.id}/block", headers=auth))

    blocks = await session.scalars(
        sa.select(UserBlock.blocked_id).where(UserBlock.blocker_id == blocker.id)
    )
    assert list(blocks) == [blocked.id]
    await session.commit()
