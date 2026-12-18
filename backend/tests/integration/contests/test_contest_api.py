"""The public contests endpoints: listings, details, leaderboards, own entries and covers."""

# Turkish names and places: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import sqlalchemy as sa
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import jsoncodec
from app.core.config import SecuritySettings, Settings
from app.core.redis import redis_manager
from app.core.storage import Bucket
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.contests.consumers import ContestDeps, handle
from app.modules.contests.enums import ContestScoring, ContestStatus, EntryStatus
from app.modules.contests.models import Contest, ContestParticipant
from app.modules.media.models import MediaAsset
from tests.factories.auth import auth_headers, create_user
from tests.factories.badges import default_badge_id
from tests.factories.contests import add_participant, create_contest
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.settings import set_user_settings
from tests.factories.social import block
from tests.factories.species import create_species
from tests.integration.contests.helpers import (
    contest,
    joined,
    observe,
    soft_delete,
    verified,
)
from tests.privacy import assert_no_raw_location

API = "/api/v1"


def _slugs(response: httpx.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["slug"] for item in response.json()["items"]]


async def test_listings_split_active_upcoming_and_past(
    session: AsyncSession, client: httpx.AsyncClient
) -> None:
    now = datetime.now(UTC)
    await create_contest(session, slug="active-late", starts_at=now - timedelta(days=1))
    await create_contest(session, slug="active-early", starts_at=now - timedelta(days=3))
    await create_contest(
        session,
        slug="upcoming-soon",
        status=ContestStatus.SCHEDULED,
        starts_at=now + timedelta(days=1),
        ends_at=now + timedelta(days=8),
    )
    await create_contest(
        session,
        slug="past-finished",
        status=ContestStatus.FINISHED,
        starts_at=now - timedelta(days=20),
        ends_at=now - timedelta(days=2),
    )
    await create_contest(
        session,
        slug="past-archived",
        status=ContestStatus.ARCHIVED,
        starts_at=now - timedelta(days=40),
        ends_at=now - timedelta(days=30),
        finalized_at=now - timedelta(days=28),
    )
    await create_contest(session, slug="secret-draft", status=ContestStatus.DRAFT)

    assert _slugs(await client.get(f"{API}/contests")) == ["active-early", "active-late"]
    assert _slugs(await client.get(f"{API}/contests", params={"status": "upcoming"})) == [
        "upcoming-soon"
    ]
    assert _slugs(await client.get(f"{API}/contests", params={"status": "past"})) == [
        "past-finished",
        "past-archived",
    ]
    invalid = await client.get(f"{API}/contests", params={"status": "draft"})
    assert invalid.status_code == 422


async def test_listings_are_keyset_paginated(
    session: AsyncSession, client: httpx.AsyncClient
) -> None:
    now = datetime.now(UTC)
    for day in range(5):
        await create_contest(
            session, slug=f"page-contest-{day}", starts_at=now - timedelta(days=5 - day)
        )

    first = await client.get(f"{API}/contests", params={"limit": 2})
    cursor = first.json()["next_cursor"]
    second = await client.get(f"{API}/contests", params={"limit": 2, "cursor": cursor})
    third = await client.get(
        f"{API}/contests", params={"limit": 2, "cursor": second.json()["next_cursor"]}
    )
    foreign = await client.get(f"{API}/contests", params={"status": "past", "cursor": cursor})

    assert _slugs(first) + _slugs(second) + _slugs(third) == [
        f"page-contest-{day}" for day in range(5)
    ]
    assert third.json()["next_cursor"] is None
    assert foreign.status_code == 422
    assert foreign.json()["code"] == "invalid_cursor"


async def test_contest_cards_carry_counts_prize_categories_and_cover(
    session: AsyncSession,
    client: httpx.AsyncClient,
    fast_security: SecuritySettings,
    api_settings: Settings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    photo = await observe(session, observer.id, species.id)
    item = await create_contest(
        session,
        slug="manisa-flora-week",
        title="Manisa Endemik Flora Haftası",
        categories=["flower", "tree"],
        region_wkt="MULTIPOLYGON(((27.2 38.45, 27.8 38.45, 27.8 38.8, 27.2 38.8, 27.2 38.45)))",
        prize_badge_id=default_badge_id("contest_champion"),
        endemic_only=True,
        scoring_rule=ContestScoring.ENDEMIC_COUNT,
    )
    await set_cover(session, item.id, photo.media_id)
    for _ in range(3):
        await joined(session, item.id, (await create_user(session, settings=fast_security)).id)

    response = await client.get(f"{API}/contests")

    (card,) = response.json()["items"]
    assert card["slug"] == "manisa-flora-week"
    assert card["categories"] == ["flower", "tree"]
    assert card["region_name"] == "Test bölgesi"
    assert card["endemic_only"] is True
    assert card["scoring_rule"] == "endemic_count"
    assert card["participant_count"] == 3
    assert card["prize_badge"]["code"] == "contest_champion"
    assert card["prize_badge"]["is_active"] is True
    assert card["cover_url"].startswith(api_settings.storage.client_endpoint_url)
    assert f"/{api_settings.storage.public_bucket}/derived/" in card["cover_url"]
    assert "region" not in card


async def set_cover(session: AsyncSession, contest_id: uuid.UUID, media_id: uuid.UUID) -> None:
    await session.execute(
        sa.update(Contest).where(Contest.id == contest_id).values(cover_media_id=media_id)
    )
    await session.commit()


async def test_the_cover_disappears_with_its_observation(
    session: AsyncSession, client: httpx.AsyncClient, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    photo = await observe(session, observer.id, species.id)
    item = await create_contest(session, slug="cover-contest")
    await set_cover(session, item.id, photo.media_id)
    shown = await client.get(f"{API}/contests/cover-contest")
    assert shown.json()["cover_url"] is not None

    await soft_delete(session, photo)

    detail = await client.get(f"{API}/contests/cover-contest")
    listed = await client.get(f"{API}/contests")
    assert detail.json()["cover_url"] is None
    assert listed.json()["items"][0]["cover_url"] is None


async def test_covers_are_never_presigned(
    session: AsyncSession, client: httpx.AsyncClient, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    photo = await observe(session, observer.id, species.id)
    # The photo's derivatives are back in the private bucket (e.g. a visibility
    # change in progress): no presigned URL is handed out, the cover is null.
    await session.execute(
        sa.update(MediaAsset)
        .where(MediaAsset.id == photo.media_id)
        .values(
            variants={
                "thumb_256": {"bucket": Bucket.ORIGINALS.value, "key": "derived/x/thumb.webp"},
                "display_1280": {"bucket": Bucket.PUBLIC.value, "key": "derived/x/display.webp"},
            }
        )
    )
    await session.commit()
    item = await create_contest(session, slug="private-cover")
    await set_cover(session, item.id, photo.media_id)

    response = await client.get(f"{API}/contests/private-cover")

    assert response.json()["cover_url"] is None


async def test_details_with_time_left_and_the_callers_standing(
    session: AsyncSession,
    client: httpx.AsyncClient,
    api_settings: Settings,
    fast_security: SecuritySettings,
) -> None:
    now = datetime.now(UTC)
    participant = await create_user(session, settings=fast_security)
    outsider = await create_user(session, settings=fast_security)
    running = await create_contest(
        session,
        slug="running-contest",
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(hours=5),
        max_entries_per_user=10,
    )
    await create_contest(
        session,
        slug="upcoming-contest",
        status=ContestStatus.SCHEDULED,
        starts_at=now + timedelta(hours=2),
        ends_at=now + timedelta(days=2),
    )
    await create_contest(
        session,
        slug="past-contest",
        status=ContestStatus.FINISHED,
        starts_at=now - timedelta(days=9),
        ends_at=now - timedelta(days=1),
    )
    await create_contest(session, slug="draft-contest", status=ContestStatus.DRAFT)
    await add_participant(
        session, contest_id=running.id, user_id=participant.id, score=2.0, entry_count=2
    )

    anonymous = await client.get(f"{API}/contests/running-contest")
    mine = await client.get(
        f"{API}/contests/running-contest", headers=auth_headers(api_settings, participant)
    )
    theirs = await client.get(
        f"{API}/contests/running-contest", headers=auth_headers(api_settings, outsider)
    )
    upcoming = await client.get(f"{API}/contests/upcoming-contest")
    past = await client.get(f"{API}/contests/past-contest")
    draft = await client.get(f"{API}/contests/draft-contest")

    body = anonymous.json()
    assert anonymous.status_code == 200
    assert body["me"] is None
    assert body["max_entries_per_user"] == 10
    assert body["finalized_at"] is None
    server_time = datetime.fromisoformat(body["server_time"])
    assert abs((server_time - datetime.now(UTC)).total_seconds()) < 60
    assert 5 * 3600 - 120 <= body["seconds_remaining"] <= 5 * 3600
    assert mine.json()["me"] == {
        "joined": True,
        "score": 2.0,
        "entry_count": 2,
        "rank": 1,
        "is_winner": False,
    }
    assert theirs.json()["me"] == {
        "joined": False,
        "score": 0.0,
        "entry_count": 0,
        "rank": None,
        "is_winner": False,
    }
    assert 2 * 3600 - 120 <= upcoming.json()["seconds_remaining"] <= 2 * 3600
    assert past.json()["seconds_remaining"] is None
    assert draft.status_code == 404
    assert draft.json()["code"] == "contest_not_found"


async def _participants(
    session: AsyncSession, contest_id: uuid.UUID, security: SecuritySettings, scores: list[Any]
) -> list[uuid.UUID]:
    now = datetime.now(UTC)
    users = []
    for score, minutes in scores:
        member = await create_user(session, settings=security)
        await add_participant(
            session,
            contest_id=contest_id,
            user_id=member.id,
            score=score,
            entry_count=int(score),
            last_scored_at=now - timedelta(minutes=minutes) if minutes is not None else None,
        )
        users.append(member.id)
    return users


async def test_the_live_leaderboard_ranks_and_hides_whom_it_must(
    session: AsyncSession,
    client: httpx.AsyncClient,
    api_settings: Settings,
    fast_security: SecuritySettings,
) -> None:
    board = await create_contest(session, slug="live-board")
    first, second, hidden, frozen, blocked_user, last = await _participants(
        session,
        board.id,
        fast_security,
        [(5.0, 10), (3.0, 30), (3.0, 40), (2.0, 5), (1.0, 5), (0.0, None)],
    )
    await set_user_settings(session, hidden, show_in_leaderboards=False)
    await session.execute(sa.update(User).where(User.id == frozen).values(status=UserStatus.FROZEN))
    await session.commit()
    viewer = await create_user(session, settings=fast_security)
    await block(session, blocked_user, viewer.id)

    response = await client.get(
        f"{API}/contests/live-board/leaderboard", headers=auth_headers(api_settings, viewer)
    )

    assert response.status_code == 200
    body = response.json()
    assert body["finalized"] is False
    assert [item["rank"] for item in body["items"]] == [1, 2, 3, 4, 5, 6]
    users = [item["user"]["id"] if item["user"] else None for item in body["items"]]
    # hidden reached 3 points before second: it ranks second, without a name.
    assert users == [str(first), None, str(second), None, None, str(last)]
    assert [item["score"] for item in body["items"]] == [5.0, 3.0, 3.0, 2.0, 1.0, 0.0]
    assert set(body["items"][0]["user"]) == {"id", "username", "display_name", "avatar_url"}
    assert {item["is_winner"] for item in body["items"]} == {False}
    assert body["me"] == {
        "joined": False,
        "score": 0.0,
        "entry_count": 0,
        "rank": None,
        "is_winner": False,
    }
    text = response.text
    for absent in (hidden, frozen, blocked_user):
        assert str(absent) not in text

    anonymous = await client.get(f"{API}/contests/live-board/leaderboard")

    assert anonymous.json()["me"] is None
    # Blocks apply per viewer: an anonymous caller sees the blocked user's name.
    assert anonymous.json()["items"][4]["user"]["id"] == str(blocked_user)


async def test_me_rank_counts_everyone_strictly_ahead(
    session: AsyncSession,
    client: httpx.AsyncClient,
    api_settings: Settings,
    fast_security: SecuritySettings,
) -> None:
    now = datetime.now(UTC)
    board = await create_contest(session, slug="rank-board")
    ahead = await _participants(session, board.id, fast_security, [(4.0, 10), (2.0, 60), (2.0, 40)])
    member = await create_user(session, settings=fast_security)
    await add_participant(
        session,
        contest_id=board.id,
        user_id=member.id,
        score=2.0,
        entry_count=2,
        last_scored_at=now - timedelta(minutes=30),
    )
    behind = await _participants(session, board.id, fast_security, [(2.0, 10), (0.0, None)])

    response = await client.get(
        f"{API}/contests/rank-board/leaderboard",
        params={"limit": 2},
        headers=auth_headers(api_settings, member),
    )

    body = response.json()
    assert [item["user"]["id"] for item in body["items"]] == [str(ahead[0]), str(ahead[1])]
    assert body["me"]["rank"] == 4
    assert body["me"]["score"] == 2.0
    assert len(behind) == 2


async def test_the_leaderboard_caches_the_shared_part_only(
    app: FastAPI,
    session: AsyncSession,
    client: httpx.AsyncClient,
    api_settings: Settings,
    fast_security: SecuritySettings,
) -> None:
    board = await create_contest(session, slug="cached-board")
    leader, member = await _participants(session, board.id, fast_security, [(3.0, 10), (1.0, 5)])
    member_user_headers = auth_headers(api_settings, await session.get_one(User, member))

    before = await client.get(
        f"{API}/contests/cached-board/leaderboard", headers=member_user_headers
    )
    await session.execute(
        sa.update(ContestParticipant)
        .where(ContestParticipant.contest_id == board.id, ContestParticipant.user_id == member)
        .values(score=9.0)
    )
    await session.commit()
    after = await client.get(
        f"{API}/contests/cached-board/leaderboard", headers=member_user_headers
    )

    assert before.json()["me"]["rank"] == 2
    # The items come from the cache; the caller's standing never does.
    assert after.json()["items"] == before.json()["items"]
    assert after.json()["me"]["rank"] == 1
    assert after.json()["me"]["score"] == 9.0
    redis: Redis = redis_manager.client
    limit = api_settings.contests.leaderboard_max
    raw = await redis.get(
        f"{api_settings.redis.key_prefix}:cache:contest-leaderboard:cached-board:{limit}"
    )
    assert raw is not None
    cached = jsoncodec.loads(raw)
    assert set(cached) == {"items", "finalized"}
    assert b'"me"' not in raw
    assert str(leader) in raw.decode()


async def test_the_leaderboard_limit_is_capped(
    session: AsyncSession, api_settings: Settings, fast_security: SecuritySettings, app: FastAPI
) -> None:
    board = await create_contest(session, slug="capped-board")
    await _participants(session, board.id, fast_security, [(float(n), n) for n in range(4)])
    app.state.settings = api_settings.model_copy(
        update={"contests": api_settings.contests.model_copy(update={"leaderboard_max": 3})}
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        capped = await http.get(f"{API}/contests/capped-board/leaderboard", params={"limit": 50})
        small = await http.get(f"{API}/contests/capped-board/leaderboard", params={"limit": 2})
        too_big = await http.get(f"{API}/contests/capped-board/leaderboard", params={"limit": 1001})

    assert len(capped.json()["items"]) == 3
    assert len(small.json()["items"]) == 2
    assert too_big.status_code == 422


async def test_a_finalised_leaderboard_shows_final_ranks_and_winners(
    session: AsyncSession,
    client: httpx.AsyncClient,
    api_settings: Settings,
    fast_security: SecuritySettings,
) -> None:
    now = datetime.now(UTC)
    board = await create_contest(
        session, slug="final-board", status=ContestStatus.FINISHED, finalized_at=now
    )
    champion = await create_user(session, settings=fast_security)
    runner_up = await create_user(session, settings=fast_security)
    await add_participant(
        session,
        contest_id=board.id,
        user_id=champion.id,
        score=4.0,
        final_rank=1,
        is_winner=True,
        last_scored_at=now,
    )
    await add_participant(
        session,
        contest_id=board.id,
        user_id=runner_up.id,
        score=4.0,
        final_rank=2,
        is_winner=False,
        last_scored_at=now - timedelta(days=1),
    )

    response = await client.get(
        f"{API}/contests/final-board/leaderboard", headers=auth_headers(api_settings, runner_up)
    )

    body = response.json()
    assert body["finalized"] is True
    assert [(item["rank"], item["user"]["id"], item["is_winner"]) for item in body["items"]] == [
        (1, str(champion.id), True),
        (2, str(runner_up.id), False),
    ]
    assert body["me"]["rank"] == 2


async def test_own_entries_list_status_points_and_the_public_card(
    session: AsyncSession,
    client: httpx.AsyncClient,
    api_settings: Settings,
    deps: ContestDeps,
    fast_security: SecuritySettings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    other = await create_user(session, settings=fast_security)
    species = await create_species(session, category_code="flower")
    limited = await contest(session, slug="entries-contest", max_entries_per_user=1)
    await joined(session, limited.id, observer.id)
    await joined(session, limited.id, other.id)
    early = await observe(session, observer.id, species.id, sensitive=True)
    late = await observe(session, observer.id, species.id, hours=1, sensitive=True)
    theirs = await observe(session, other.id, species.id)
    for item in (early, late, theirs):
        await handle(verified(item), deps=deps)

    response = await client.get(
        f"{API}/contests/entries-contest/entries/mine", headers=auth_headers(api_settings, observer)
    )
    anonymous = await client.get(f"{API}/contests/entries-contest/entries/mine")

    assert response.status_code == 200
    items = {item["observation_id"]: item for item in response.json()["items"]}
    assert set(items) == {str(early.id), str(late.id)}
    assert items[str(early.id)]["status"] == EntryStatus.COUNTED.value
    assert items[str(early.id)]["points"] == 1.0
    assert items[str(late.id)]["status"] == EntryStatus.DISQUALIFIED.value
    card = items[str(early.id)]["observation"]
    assert card["species"]["id"] == str(species.id)
    assert card["category_code"] == "flower"
    assert card["location"]["visibility"] == "generalized"
    assert card["location"]["cell"]["resolution"] == 6
    assert card["media"]["thumb_url"] is not None
    assert_no_raw_location(
        response.json(),
        latitude=SPIL_LATITUDE,
        longitude=SPIL_LONGITUDE,
        altitude_m=SPIL_ALTITUDE_M,
    )
    assert anonymous.status_code == 401
