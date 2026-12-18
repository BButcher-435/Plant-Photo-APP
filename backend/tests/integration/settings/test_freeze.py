"""Freeze, ban and reactivation (sections 9.3 and 9.4, decisions D46 and D47).

Nothing is rewritten at freeze or ban time: every surface hides the
non-active account at read time, and reactivation restores everything
without repair.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.auth.service import set_account_status
from app.modules.badges.models import UserBadge
from app.modules.badges.rules import RULE_CONTEST_PRIZE
from app.modules.contests.enums import ContestStatus
from app.modules.contests.lifecycle import run_lifecycle
from app.modules.notifications.models import Notification
from tests.factories.agenda import create_verified_observation
from tests.factories.auth import DEFAULT_PASSWORD, create_user
from tests.factories.badges import create_badge
from tests.factories.contests import add_participant, create_contest
from tests.factories.settings import set_user_settings
from tests.factories.species import create_species
from tests.integration.settings.helpers import API, bearer, drain, headers, login, tokens_of

# Posts and follows are written through the API: the counters must stay exact (contract 15.13).
pytestmark = pytest.mark.usefixtures("counters_consistent")

NOTE = "Bozkırda çiçek açan çiğdemler."  # noqa: RUF001 - Turkish dotless i


@dataclass(frozen=True, slots=True)
class World:
    owner: User
    viewer: User
    owner_email: str
    post_id: str
    observation_id: uuid.UUID
    conversation_id: str
    prize_badge_id: uuid.UUID
    contest_id: uuid.UUID


async def _explore_ids(client: httpx.AsyncClient) -> set[str]:
    response = await client.get(f"{API}/feed/explore")
    assert response.status_code == 200, response.text
    return {item["post"]["id"] for item in response.json()["items"]}


async def _counterpart(
    client: httpx.AsyncClient, settings: Settings, viewer: User
) -> dict[str, Any]:
    response = await client.get(f"{API}/messages/conversations", headers=headers(settings, viewer))
    assert response.status_code == 200, response.text
    (conversation,) = response.json()["items"]
    found: dict[str, Any] = conversation
    return found


@pytest.fixture
async def world(client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings) -> World:
    owner = await create_user(session, settings=api_settings.security)
    viewer = await create_user(session, settings=api_settings.security)
    assert owner.email is not None
    await set_user_settings(session, viewer.id, messages_from="everyone")
    owner_auth = headers(api_settings, owner)

    post = await client.post(
        f"{API}/posts", json={"kind": "note", "body": NOTE}, headers=owner_auth
    )
    assert post.status_code == 201, post.text
    species = await create_species(session)
    observation = await create_verified_observation(
        session, user_id=owner.id, species_id=species.id, is_location_sensitive=False
    )
    opened = await client.post(
        f"{API}/messages/conversations", json={"user_id": str(viewer.id)}, headers=owner_auth
    )
    assert opened.status_code == 201, opened.text
    conversation_id = opened.json()["id"]
    sent = await client.post(
        f"{API}/messages/conversations/{conversation_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "kind": "text", "body": "Merhaba!"},
        headers=owner_auth,
    )
    assert sent.status_code == 201, sent.text
    prize = await create_badge(
        session, rule_type=RULE_CONTEST_PRIZE, rule_params={}, is_active=False
    )
    grace = timedelta(hours=api_settings.contests.finalize_grace_hours)
    ended = datetime.now(UTC) - grace - timedelta(hours=1)
    contest = await create_contest(
        session,
        status=ContestStatus.FINISHED,
        starts_at=ended - timedelta(days=7),
        ends_at=ended,
        prize_badge_id=prize.id,
    )
    await add_participant(
        session, contest_id=contest.id, user_id=owner.id, score=5.0, entry_count=5
    )
    await add_participant(
        session, contest_id=contest.id, user_id=viewer.id, score=1.0, entry_count=1
    )
    await drain(api_settings)
    return World(
        owner=owner,
        viewer=viewer,
        owner_email=owner.email,
        post_id=post.json()["post"]["id"],
        observation_id=observation.id,
        conversation_id=conversation_id,
        prize_badge_id=prize.id,
        contest_id=contest.id,
    )


async def test_a_frozen_account_is_hidden_everywhere_and_restored_by_reactivation(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    world: World,
    redis: Redis,
) -> None:
    owner, viewer = world.owner, world.viewer
    viewer_auth = headers(api_settings, viewer)
    tokens = await tokens_of(client, owner)
    assert world.post_id in await _explore_ids(client)
    assert (await _counterpart(client, api_settings, viewer))["counterpart"] is not None

    frozen = await client.post(
        f"{API}/account/freeze",
        json={"password": DEFAULT_PASSWORD},
        headers=bearer(tokens["access_token"]),
    )

    assert frozen.status_code == 204
    assert frozen.headers["Cache-Control"] == "no-store"
    # Every session ends; login reveals the state only with the right password.
    assert (await client.get(f"{API}/account", headers=bearer(tokens["access_token"]))).json()[
        "code"
    ] == "token_revoked"
    refresh = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert refresh.status_code == 401
    assert (await login(client, world.owner_email)).json()["code"] == "account_frozen"
    assert (await login(client, world.owner_email, "Wrong-Password-2026")).status_code == 401
    # Profile resources answer 404, to the viewer and to anonymous callers alike.
    for path in ("", "/journal", "/badges", "/posts", "/followers"):
        for auth in (viewer_auth, {}):
            response = await client.get(f"{API}/users/{owner.id}{path}", headers=auth)
            assert response.status_code == 404, (path, response.text)
    # Public science stays, without the observer.
    detail = await client.get(f"{API}/observations/{world.observation_id}", headers=viewer_auth)
    assert detail.status_code == 200
    assert detail.json()["user"] is None
    # The feed skips the post without a tombstone.
    assert world.post_id not in await _explore_ids(client)
    post_hash = await redis.hgetall(f"{api_settings.redis.key_prefix}:feed:post:{world.post_id}")
    assert post_hash.get(b"deleted") != b"1"
    # The conversation stays readable; the counterpart is hidden and cannot be written to.
    conversation = await _counterpart(client, api_settings, viewer)
    assert conversation["counterpart"] is None
    assert conversation["can_send"] is False
    # New follows are refused.
    follow = await client.put(f"{API}/users/{owner.id}/follow", headers=viewer_auth)
    assert follow.status_code == 404

    reactivated = await client.post(
        f"{API}/auth/reactivate", json={"email": world.owner_email, "password": DEFAULT_PASSWORD}
    )

    assert reactivated.status_code == 200, reactivated.text
    assert reactivated.headers["Cache-Control"] == "no-store"
    assert reactivated.json()["user"]["status"] == "active"
    fresh = reactivated.json()["tokens"]["access_token"]
    assert (await client.get(f"{API}/account", headers=bearer(fresh))).is_success
    assert (await client.get(f"{API}/users/{owner.id}", headers=viewer_auth)).status_code == 200
    assert world.post_id in await _explore_ids(client)
    restored = await client.get(f"{API}/observations/{world.observation_id}", headers=viewer_auth)
    assert restored.json()["user"]["id"] == str(owner.id)
    conversation = await _counterpart(client, api_settings, viewer)
    assert conversation["counterpart"]["id"] == str(owner.id)
    assert conversation["can_send"] is True
    assert (await session.scalar(sa.select(User.frozen_at).where(User.id == owner.id))) is None


async def test_a_contest_finalised_while_frozen_awards_the_prize_but_notifies_nobody_frozen(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, world: World
) -> None:
    owner, viewer = world.owner, world.viewer
    frozen = await client.post(
        f"{API}/account/freeze",
        json={"password": DEFAULT_PASSWORD},
        headers=headers(api_settings, owner),
    )
    assert frozen.status_code == 204

    report = await run_lifecycle(db.sessionmaker, settings=api_settings)
    await drain(api_settings)

    assert report.finalized == 1
    prize = await session.scalar(
        sa.select(UserBadge.user_id).where(UserBadge.badge_id == world.prize_badge_id)
    )
    assert prize == owner.id
    results = {
        row.user_id
        for row in await session.execute(
            sa.select(Notification.user_id).where(Notification.kind == "contest_result")
        )
    }
    assert results == {viewer.id}
    reactivated = await client.post(
        f"{API}/auth/reactivate", json={"email": world.owner_email, "password": DEFAULT_PASSWORD}
    )
    assert reactivated.status_code == 200
    badges = await client.get(
        f"{API}/users/{owner.id}/badges", headers=headers(api_settings, viewer)
    )
    assert str(world.prize_badge_id) in {item["badge"]["id"] for item in badges.json()["items"]}


async def test_a_banned_account_cannot_reactivate_and_is_hidden(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, world: World
) -> None:
    await set_account_status(session, world.owner.id, UserStatus.BANNED)
    await session.commit()

    reactivate = await client.post(
        f"{API}/auth/reactivate", json={"email": world.owner_email, "password": DEFAULT_PASSWORD}
    )
    login_answer = await login(client, world.owner_email)

    assert reactivate.status_code == 403
    assert reactivate.json()["code"] == "account_banned"
    assert reactivate.headers["Cache-Control"] == "no-store"
    assert login_answer.json()["code"] == "account_banned"
    profile = await client.get(
        f"{API}/users/{world.owner.id}", headers=headers(api_settings, world.viewer)
    )
    assert profile.status_code == 404
    assert world.post_id not in await _explore_ids(client)
    assert await session.scalar(sa.select(User.status).where(User.id == world.owner.id)) is (
        UserStatus.BANNED
    )


@pytest.mark.parametrize(
    ("email", "password"),
    [("nobody-at-all@example.org", DEFAULT_PASSWORD), (None, "Wrong-Password-2026")],
)
async def test_reactivation_with_wrong_credentials_is_refused(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    email: str | None,
    password: str,
) -> None:
    user = await create_user(session, settings=api_settings.security, status=UserStatus.FROZEN)

    response = await client.post(
        f"{API}/auth/reactivate", json={"email": email or user.email, "password": password}
    )

    assert response.status_code == 401
    assert response.json()["code"] == "invalid_credentials"
    assert response.headers["Cache-Control"] == "no-store"
    assert await session.scalar(sa.select(User.status).where(User.id == user.id)) is (
        UserStatus.FROZEN
    )


async def test_reactivating_an_active_account_is_a_login(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security, token_version=3)

    response = await client.post(
        f"{API}/auth/reactivate", json={"email": user.email, "password": DEFAULT_PASSWORD}
    )

    assert response.status_code == 200
    assert response.json()["user"]["id"] == str(user.id)
    assert await session.scalar(sa.select(User.token_version).where(User.id == user.id)) == 3
    bad = await client.post(f"{API}/auth/reactivate", json={"email": user.email})
    assert bad.status_code == 422
    assert bad.headers["Cache-Control"] == "no-store"


async def test_a_wrong_password_does_not_freeze(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)

    response = await client.post(
        f"{API}/account/freeze",
        json={"password": "Wrong-Password-2026"},
        headers=headers(api_settings, user),
    )

    assert response.status_code == 403
    assert response.json()["code"] == "invalid_password"
    assert await session.scalar(sa.select(User.status).where(User.id == user.id)) is (
        UserStatus.ACTIVE
    )
