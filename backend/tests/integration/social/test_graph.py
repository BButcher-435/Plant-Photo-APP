"""Follows, follow requests, blocks and profile headers (contract 7.6, 7.7, 15.6)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User, UserProfile
from app.modules.notifications.enums import NotificationKind
from app.modules.settings.enums import ProfileVisibility
from app.modules.social import service
from app.modules.social.enums import FollowStatus
from app.modules.social.models import Follow, UserBlock
from tests.factories.auth import create_user
from tests.factories.notifications import notifications_of
from tests.factories.settings import set_user_settings
from tests.integration.social.helpers import API, create_note, drain, events_of, headers

pytestmark = pytest.mark.usefixtures("counters_consistent")


async def _users(session: AsyncSession, settings: Settings, count: int) -> list[User]:
    return [await create_user(session, settings=settings.security) for _ in range(count)]


async def _follow(
    client: httpx.AsyncClient, settings: Settings, follower: User, followee: User | uuid.UUID
) -> httpx.Response:
    target = followee.id if isinstance(followee, User) else followee
    return await client.put(f"{API}/users/{target}/follow", headers=headers(settings, follower))


async def _counters(session: AsyncSession, user: User) -> tuple[int, int, int]:
    row = (
        await session.execute(
            sa.select(
                UserProfile.follower_count, UserProfile.following_count, UserProfile.post_count
            ).where(UserProfile.user_id == user.id)
        )
    ).one()
    await session.commit()
    return int(row[0]), int(row[1]), int(row[2])


async def _edge(session: AsyncSession, follower: User, followee: User) -> FollowStatus | None:
    status = await session.scalar(
        sa.select(Follow.status).where(
            Follow.follower_id == follower.id, Follow.followee_id == followee.id
        )
    )
    await session.commit()
    return FollowStatus(status) if status is not None else None


# --- Follows --------------------------------------------------------------------------------


async def test_a_public_profile_is_followed_at_once(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    follower, followee = await _users(session, api_settings, 2)

    first = await _follow(client, api_settings, follower, followee)
    again = await _follow(client, api_settings, follower, followee)

    assert first.json() == again.json() == {"status": "accepted"}
    assert await _counters(session, followee) == (1, 0, 0)
    assert await _counters(session, follower) == (0, 1, 0)
    events = await events_of(session, "follow.created")
    assert events == [
        {"follower_id": str(follower.id), "followee_id": str(followee.id), "status": "accepted"}
    ]
    await drain(api_settings)
    (notification,) = await notifications_of(session, followee.id)
    assert (notification.kind, notification.actor_id) == (
        NotificationKind.NEW_FOLLOWER,
        follower.id,
    )

    unfollowed = await client.delete(
        f"{API}/users/{followee.id}/follow", headers=headers(api_settings, follower)
    )
    repeated = await client.delete(
        f"{API}/users/{followee.id}/follow", headers=headers(api_settings, follower)
    )
    assert (unfollowed.status_code, repeated.status_code) == (204, 204)
    assert await _counters(session, followee) == (0, 0, 0)
    assert await _edge(session, follower, followee) is None


async def test_a_private_profile_takes_requests(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    owner, first, second = await _users(session, api_settings, 3)
    await set_user_settings(session, owner.id, profile_visibility=ProfileVisibility.PRIVATE)

    assert (await _follow(client, api_settings, first, owner)).json() == {"status": "pending"}
    assert (await _follow(client, api_settings, second, owner)).json() == {"status": "pending"}
    assert await _counters(session, owner) == (0, 0, 0)
    requests = await client.get(f"{API}/me/follow-requests", headers=headers(api_settings, owner))
    assert requests.headers["cache-control"] == "no-store"
    assert [item["user"]["id"] for item in requests.json()["items"]] == [
        str(second.id),
        str(first.id),
    ]

    accepted = await client.post(
        f"{API}/me/follow-requests/{first.id}/accept", headers=headers(api_settings, owner)
    )
    declined = await client.post(
        f"{API}/me/follow-requests/{second.id}/decline", headers=headers(api_settings, owner)
    )
    missing = await client.post(
        f"{API}/me/follow-requests/{second.id}/accept", headers=headers(api_settings, owner)
    )

    assert (accepted.status_code, declined.status_code) == (204, 204)
    assert (missing.status_code, missing.json()["code"]) == (404, "follow_request_not_found")
    assert await _edge(session, first, owner) is FollowStatus.ACCEPTED
    assert await _edge(session, second, owner) is None
    assert await _counters(session, owner) == (1, 0, 0)
    assert await _counters(session, first) == (0, 1, 0)
    assert await events_of(session, "follow.accepted") == [
        {"follower_id": str(first.id), "followee_id": str(owner.id)}
    ]
    await drain(api_settings)
    kinds = [row.kind for row in await notifications_of(session, first.id)]
    assert kinds == [NotificationKind.FOLLOW_ACCEPTED]


async def test_a_follower_is_removed_by_the_followee(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    follower, followee = await _users(session, api_settings, 2)
    await _follow(client, api_settings, follower, followee)

    removed = await client.delete(
        f"{API}/me/followers/{follower.id}", headers=headers(api_settings, followee)
    )
    again = await client.delete(
        f"{API}/me/followers/{follower.id}", headers=headers(api_settings, followee)
    )

    assert (removed.status_code, again.status_code) == (204, 204)
    assert await _edge(session, follower, followee) is None
    assert await _counters(session, followee) == (0, 0, 0)


async def test_follow_errors(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user, frozen = await _users(session, api_settings, 2)
    await session.execute(
        sa.update(User).where(User.id == frozen.id).values(status=UserStatus.FROZEN)
    )
    await session.commit()

    own = await _follow(client, api_settings, user, user)
    inactive = await _follow(client, api_settings, user, frozen)
    unknown = await _follow(client, api_settings, user, uuid.uuid4())

    assert (own.status_code, own.json()["code"]) == (422, "cannot_follow_self")
    assert (inactive.status_code, inactive.json()["code"]) == (404, "user_not_found")
    assert unknown.json()["code"] == "user_not_found"


async def test_leaving_private_accepts_every_request_in_bulk(
    session: AsyncSession, api_settings: Settings, worker_resources: Settings
) -> None:
    owner, early = await _users(session, api_settings, 2)
    await set_user_settings(session, owner.id, profile_visibility=ProfileVisibility.PRIVATE)
    requesters = 6000
    await session.execute(
        sa.text(
            """
            INSERT INTO users (id, email, password_hash, role, status, token_version)
            SELECT gen_random_uuid(), 'bulk' || n || '@example.org', 'x', 'user', 'active', 0
            FROM generate_series(1, :n) AS n
            """
        ),
        {"n": requesters},
    )
    await session.execute(
        sa.text(
            """
            INSERT INTO user_profiles (user_id, username)
            SELECT id, 'b' || substr(replace(id::text, '-', ''), 1, 24) FROM users
            WHERE email LIKE 'bulk%@example.org'
            """
        )
    )
    await session.execute(
        sa.text(
            """
            INSERT INTO follows (follower_id, followee_id, status)
            SELECT id, :owner, 'pending' FROM users WHERE email LIKE 'bulk%@example.org'
            """
        ),
        {"owner": owner.id},
    )
    await session.commit()
    async with db.sessionmaker() as work:
        await service.follow_user(work, follower_id=early.id, followee_id=owner.id)
        await work.commit()

    async with db.sessionmaker() as work:
        accepted = await service.accept_pending_requests(work, owner.id)
        await work.commit()

    assert accepted == requesters + 1
    assert await _counters(session, owner) == (requesters + 1, 0, 0)
    pending = await session.scalar(
        sa.select(sa.func.count()).select_from(Follow).where(Follow.status == FollowStatus.PENDING)
    )
    assert pending == 0
    assert len(await events_of(session, "follow.accepted")) == requesters + 1


async def test_a_block_concurrent_with_the_bulk_accept_leaves_exact_counters(
    session: AsyncSession, api_settings: Settings, worker_resources: Settings
) -> None:
    owner, *requesters = await _users(session, api_settings, 8)
    await set_user_settings(session, owner.id, profile_visibility=ProfileVisibility.PRIVATE)
    for requester in requesters:
        async with db.sessionmaker() as work:
            await service.follow_user(work, follower_id=requester.id, followee_id=owner.id)
            await work.commit()
    blocked = requesters[3]

    async def accept() -> int:
        async with db.sessionmaker() as work:
            count = await service.accept_pending_requests(work, owner.id)
            await work.commit()
            return count

    async def block_one() -> None:
        async with db.sessionmaker() as work:
            await service.block_user(
                work, blocker_id=owner.id, blocked_id=blocked.id, max_blocks=10
            )
            await work.commit()

    await asyncio.gather(accept(), block_one())

    assert await _edge(session, blocked, owner) is None
    followers, _, _ = await _counters(session, owner)
    assert followers == len(requesters) - 1


async def test_a_pending_edge_is_healed_by_the_next_follow(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    follower, owner = await _users(session, api_settings, 2)
    await set_user_settings(session, owner.id, profile_visibility=ProfileVisibility.PRIVATE)
    assert (await _follow(client, api_settings, follower, owner)).json() == {"status": "pending"}
    # The profile left private without accepting the request (a raced bulk accept).
    await set_user_settings(session, owner.id, profile_visibility=ProfileVisibility.PUBLIC)

    healed = await _follow(client, api_settings, follower, owner)

    assert healed.json() == {"status": "accepted"}
    assert await _counters(session, owner) == (1, 0, 0)
    assert len(await events_of(session, "follow.accepted")) == 1


async def test_follow_and_block_issued_concurrently_never_leave_an_edge(
    session: AsyncSession, api_settings: Settings, worker_resources: Settings
) -> None:
    pairs = [await _users(session, api_settings, 2) for _ in range(6)]

    async def follow(follower: User, followee: User) -> None:
        async with db.sessionmaker() as work:
            try:
                await service.follow_user(work, follower_id=follower.id, followee_id=followee.id)
                await work.commit()
            except auth_service.UserNotFoundError:
                await work.rollback()

    async def block(blocker: User, blocked: User) -> None:
        async with db.sessionmaker() as work:
            await service.block_user(
                work, blocker_id=blocker.id, blocked_id=blocked.id, max_blocks=5
            )
            await work.commit()

    await asyncio.gather(
        *(coroutine for a, b in pairs for coroutine in (follow(a, b), block(b, a)))
    )

    edges = await session.scalar(sa.select(sa.func.count()).select_from(Follow))
    blocks = await session.scalar(sa.select(sa.func.count()).select_from(UserBlock))
    await session.commit()
    assert (edges, blocks) == (0, len(pairs))


async def test_follow_and_unfollow_races_keep_counters_exact(
    session: AsyncSession, api_settings: Settings, worker_resources: Settings
) -> None:
    followee, *followers = await _users(session, api_settings, 6)

    async def churn(follower: User) -> None:
        for _ in range(3):
            async with db.sessionmaker() as work:
                await service.follow_user(work, follower_id=follower.id, followee_id=followee.id)
                await work.commit()
            async with db.sessionmaker() as work:
                await service.unfollow_user(work, follower_id=follower.id, followee_id=followee.id)
                await work.commit()
        async with db.sessionmaker() as work:
            await service.follow_user(work, follower_id=follower.id, followee_id=followee.id)
            await work.commit()

    await asyncio.gather(*(churn(follower) for follower in followers))

    assert await _counters(session, followee) == (len(followers), 0, 0)


# --- Lists ----------------------------------------------------------------------------------


async def test_follower_lists_are_gated_and_skip_hidden_users(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    owner, viewer, visible, frozen, blocked = await _users(session, api_settings, 5)
    for follower in (viewer, visible, frozen, blocked):
        await _follow(client, api_settings, follower, owner)
    await _follow(client, api_settings, viewer, visible)
    await session.execute(
        sa.update(User).where(User.id == frozen.id).values(status=UserStatus.FROZEN)
    )
    await session.commit()
    await client.put(f"{API}/users/{blocked.id}/block", headers=headers(api_settings, viewer))

    response = await client.get(
        f"{API}/users/{owner.id}/followers", headers=headers(api_settings, viewer)
    )
    following = await client.get(
        f"{API}/users/{viewer.id}/following", headers=headers(api_settings, viewer)
    )

    items = response.json()["items"]
    assert [item["user"]["id"] for item in items] == [str(visible.id), str(viewer.id)]
    statuses = {item["user"]["id"]: item["viewer_follow_status"] for item in items}
    assert statuses == {str(visible.id): "accepted", str(viewer.id): None}
    assert {item["user"]["id"] for item in following.json()["items"]} == {
        str(owner.id),
        str(visible.id),
    }
    await set_user_settings(session, owner.id, profile_visibility=ProfileVisibility.FOLLOWERS)
    stranger = await create_user(session, settings=api_settings.security)
    gated = await client.get(
        f"{API}/users/{owner.id}/followers", headers=headers(api_settings, stranger)
    )
    assert (gated.status_code, gated.json()["code"]) == (404, "user_not_found")
    allowed = await client.get(
        f"{API}/users/{owner.id}/following", headers=headers(api_settings, viewer)
    )
    assert allowed.status_code == 200


async def test_follower_lists_page_with_a_cursor(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    owner, *followers = await _users(session, api_settings, 6)
    for follower in followers:
        await _follow(client, api_settings, follower, owner)

    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = await client.get(f"{API}/users/{owner.id}/followers", params=params)
        seen.extend(item["user"]["id"] for item in page.json()["items"])
        cursor = page.json()["next_cursor"]
        if cursor is None:
            break

    assert seen == [str(follower.id) for follower in followers[::-1]]


# --- Blocks ---------------------------------------------------------------------------------


async def test_a_block_removes_both_edges_and_hides_everything_both_ways(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    blocker, blocked = await _users(session, api_settings, 2)
    await _follow(client, api_settings, blocker, blocked)
    await _follow(client, api_settings, blocked, blocker)
    post_id = (await create_note(client, api_settings, blocker))["post"]["id"]

    first = await client.put(
        f"{API}/users/{blocked.id}/block", headers=headers(api_settings, blocker)
    )
    again = await client.put(
        f"{API}/users/{blocked.id}/block", headers=headers(api_settings, blocker)
    )

    assert (first.status_code, again.status_code) == (204, 204)
    assert await _edge(session, blocker, blocked) is None
    assert await _edge(session, blocked, blocker) is None
    assert await _counters(session, blocker) == (0, 0, 1)
    assert await _counters(session, blocked) == (0, 0, 0)
    for viewer, target in ((blocker, blocked), (blocked, blocker)):
        profile = await client.get(
            f"{API}/users/{target.id}", headers=headers(api_settings, viewer)
        )
        assert (profile.status_code, profile.json()["code"]) == (404, "user_not_found")
    hidden = await client.get(f"{API}/posts/{post_id}", headers=headers(api_settings, blocked))
    assert hidden.status_code == 404
    refollow = await _follow(client, api_settings, blocked, blocker)
    assert refollow.json()["code"] == "user_not_found"
    listed = await client.get(f"{API}/me/blocks", headers=headers(api_settings, blocker))
    assert listed.headers["cache-control"] == "no-store"
    assert listed.json()["items"][0]["user_id"] == str(blocked.id)
    assert listed.json()["items"][0]["user"]["id"] == str(blocked.id)

    unblocked = await client.delete(
        f"{API}/users/{blocked.id}/block", headers=headers(api_settings, blocker)
    )
    assert unblocked.status_code == 204
    shown = await client.get(f"{API}/users/{blocker.id}", headers=headers(api_settings, blocked))
    assert shown.status_code == 200


async def test_block_rules(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user, frozen, deleted = await _users(session, api_settings, 3)
    await session.execute(
        sa.update(User).where(User.id == frozen.id).values(status=UserStatus.FROZEN)
    )
    await session.commit()
    gone = await create_user(session, status=UserStatus.DELETED)

    own = await client.put(f"{API}/users/{user.id}/block", headers=headers(api_settings, user))
    frozen_ok = await client.put(
        f"{API}/users/{frozen.id}/block", headers=headers(api_settings, user)
    )
    anonymised = await client.put(
        f"{API}/users/{gone.id}/block", headers=headers(api_settings, user)
    )
    unknown = await client.put(
        f"{API}/users/{uuid.uuid4()}/block", headers=headers(api_settings, user)
    )

    assert (own.status_code, own.json()["code"]) == (422, "cannot_block_self")
    assert frozen_ok.status_code == 204
    assert anonymised.json()["code"] == unknown.json()["code"] == "user_not_found"
    assert deleted.id != gone.id


@pytest.mark.parametrize("social_overrides", [{"max_blocks_per_user": 2}])
async def test_the_block_limit_is_enforced(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user, *targets = await _users(session, api_settings, 4)

    statuses = [
        (await client.put(f"{API}/users/{target.id}/block", headers=headers(api_settings, user)))
        for target in targets
    ]

    assert [response.status_code for response in statuses] == [204, 204, 409]
    assert statuses[2].json()["code"] == "block_limit_reached"
    # Repeating an existing block stays possible at the limit.
    repeated = await client.put(
        f"{API}/users/{targets[0].id}/block", headers=headers(api_settings, user)
    )
    assert repeated.status_code == 204


async def test_no_notification_is_created_across_a_block(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, liker = await _users(session, api_settings, 2)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    liked = await client.put(f"{API}/posts/{post_id}/like", headers=headers(api_settings, liker))
    assert liked.status_code == 200
    await client.put(f"{API}/users/{liker.id}/block", headers=headers(api_settings, author))

    await drain(api_settings)

    assert await notifications_of(session, author.id) == []


# --- Profile header -------------------------------------------------------------------------


async def test_the_profile_header_and_lookup(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    owner = await create_user(
        session,
        settings=api_settings.security,
        username="orman_gezgini",
        display_name="Orman Gezgini",
        bio="Doğa yürüyüşleri",
        location_label="Ege",
    )
    viewer, stranger = await _users(session, api_settings, 2)
    await _follow(client, api_settings, viewer, owner)
    await _follow(client, api_settings, owner, viewer)
    await create_note(client, api_settings, owner)
    await set_user_settings(session, owner.id, profile_visibility=ProfileVisibility.PRIVATE)

    as_follower = await client.get(f"{API}/users/{owner.id}", headers=headers(api_settings, viewer))
    as_stranger = await client.get(
        f"{API}/users/{owner.id}", headers=headers(api_settings, stranger)
    )
    as_owner = await client.get(f"{API}/users/{owner.id}", headers=headers(api_settings, owner))
    looked_up = await client.get(f"{API}/users/lookup", params={"username": "ORMAN_GEZGINI"})

    body = as_follower.json()
    assert body == {
        "id": str(owner.id),
        "username": "orman_gezgini",
        "display_name": "Orman Gezgini",
        "avatar_url": None,
        "bio": "Doğa yürüyüşleri",
        "location_label": "Ege",
        "profile_visibility": "private",
        "follower_count": 1,
        "following_count": 1,
        "post_count": 1,
        "content_visible": True,
        "is_self": False,
        "viewer_follow_status": "accepted",
        "follows_viewer": True,
    }
    hidden = as_stranger.json()
    assert (hidden["content_visible"], hidden["location_label"], hidden["bio"]) == (
        False,
        None,
        "Doğa yürüyüşleri",
    )
    assert hidden["viewer_follow_status"] is None
    assert as_owner.json()["is_self"] is True
    assert looked_up.json()["id"] == str(owner.id)
    assert looked_up.json()["content_visible"] is False
    missing = await client.get(f"{API}/users/lookup", params={"username": "yok_boyle_biri"})
    assert (missing.status_code, missing.json()["code"]) == (404, "user_not_found")
    assert (await client.get(f"{API}/users/{uuid.uuid4()}")).status_code == 404


async def test_non_active_and_anonymised_profiles_are_404(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    frozen = await create_user(session, settings=api_settings.security, status=UserStatus.FROZEN)
    banned = await create_user(session, settings=api_settings.security, status=UserStatus.BANNED)
    deleted = await create_user(session, status=UserStatus.DELETED)

    for user in (frozen, banned, deleted):
        response = await client.get(f"{API}/users/{user.id}")
        assert (response.status_code, response.json()["code"]) == (404, "user_not_found")
