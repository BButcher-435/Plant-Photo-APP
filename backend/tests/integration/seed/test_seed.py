"""The seed against the test database, the test Redis and the session's S3 buckets.

The full run builds the designed world through the API and verifies it
(section 11.6); the test then checks what the design adds on top (journals,
heatmap resolutions, explore, notifications, counters), that a second run
writes nothing (equal row counts in every table, no new outbox row, no new
refresh token, no login) and sweeps the public responses and Redis for the
raw observation points. A run cut off half way is completed by the next one.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, Final

import pytest
import sqlalchemy as sa
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.events.models import ProcessedEvent
from app.main import create_app
from app.modules.agenda.models import JournalEntry
from app.modules.map.models import HeatmapCell
from app.modules.notifications.models import Notification
from app.modules.observations.models import Observation
from app.modules.social.models import Bookmark, Comment, Follow, Like, Post
from app.seed import data, runner
from app.seed.runner import DEFAULT_SEED_PASSWORD, run_seed, seed_settings
from tests.integration.seed.helpers import Sweep, snapshot, table_counts, user_ids
from tests.invariants import assert_post_counters_consistent, assert_profile_counters_consistent
from tests.privacy import assert_no_raw_location, assert_no_raw_location_in_redis

pytestmark = pytest.mark.slow

# Budget of one complete first run (section 12.3).
SEED_BUDGET_SECONDS: Final = 90.0
TURKEY_BBOX: Final = "25.6,35.6,44.9,42.4"


def _bbox_around(latitude: float, longitude: float, half: float = 0.05) -> str:
    return f"{longitude - half},{latitude - half},{longitude + half},{latitude + half}"


async def _count(session: AsyncSession, statement: sa.Select[Any]) -> int:
    value = await session.scalar(statement)
    await session.rollback()
    return int(value or 0)


async def _assert_world(session: AsyncSession, settings: Settings) -> None:
    """What the design asks of the world beyond the seed's own verification."""
    verified = await _count(
        session,
        sa.select(sa.func.count())
        .select_from(Observation)
        .where(Observation.status == "verified", Observation.deleted_at.is_(None)),
    )
    assert verified >= 27
    journal = await _count(session, sa.select(sa.func.count()).select_from(JournalEntry))
    assert journal == verified
    resolutions = set(await session.scalars(sa.select(HeatmapCell.resolution).distinct()))
    await session.rollback()
    assert resolutions and resolutions <= set(settings.geo.heatmap_h3_resolutions)
    accepted = await _count(
        session,
        sa.select(sa.func.count()).select_from(Follow).where(Follow.status == "accepted"),
    )
    assert accepted == len(data.FOLLOWS)
    assert await _count(session, sa.select(sa.func.count()).select_from(Like)) == len(data.LIKES)
    assert await _count(
        session,
        sa.select(sa.func.count()).select_from(Comment).where(Comment.parent_id.is_not(None)),
    ) == sum(comment.parent is not None for comment in data.COMMENTS)
    assert await _count(session, sa.select(sa.func.count()).select_from(Comment)) == len(
        data.COMMENTS
    )
    bookmarks = await _count(session, sa.select(sa.func.count()).select_from(Bookmark))
    assert bookmarks == len(data.BOOKMARKS) + len(data.SPECIES_BOOKMARKS)
    user_posts = await _count(
        session,
        sa.select(sa.func.count()).select_from(Post).where(Post.kind.in_(("photo", "note"))),
    )
    assert user_posts == len(data.POSTS)
    # Every notification created from an event id is backed by the consumer's claim.
    rows = (await session.execute(sa.select(Notification.dedupe_key))).scalars().all()
    claims = {
        event_id
        for event_id in await session.scalars(
            sa.select(ProcessedEvent.event_id).where(ProcessedEvent.consumer == "notifications")
        )
    }
    await session.rollback()
    event_keyed = 0
    for key in rows:
        assert key is not None
        try:
            event_id = uuid.UUID(key.split(":", 1)[0])
        except ValueError:
            continue
        event_keyed += 1
        assert event_id in claims, key
    assert event_keyed > 0
    await assert_profile_counters_consistent(session)
    await assert_post_counters_consistent(session)
    await session.rollback()


async def _sweep(settings: Settings, session: AsyncSession) -> Sweep:
    """Read the public surfaces (and a participant's DMs) the way the clients do."""
    ids = await user_ids(session)
    observations = {
        row.id: row.status == "verified" and row.visibility == "public"
        for row in await session.execute(
            sa.select(Observation.id, Observation.status, Observation.visibility)
        )
    }
    await session.rollback()
    sensitive = {item.scientific_name for item in data.SPECIES if item.is_location_sensitive}
    application = create_app(seed_settings(settings))
    async with LifespanManager(application):
        transport = ASGITransport(app=application)
        async with AsyncClient(transport=transport, base_url="http://test") as http:
            sweep = Sweep(http)
            # Every demo account logs in with the shared password after the rerun,
            # except the frozen one (with the right password: 403 account_frozen).
            for user in data.USERS:
                if user.frozen:
                    response = await http.post(
                        "/api/v1/auth/login",
                        json={"email": user.email, "password": DEFAULT_SEED_PASSWORD},
                    )
                    assert response.status_code == 403, response.text
                    assert response.json()["code"] == "account_frozen"
                else:
                    await sweep.login(user.key)
            explore = await sweep.pages("/feed/explore", limit=50)
            assert explore
            assert {item["post"]["visibility"] for item in explore} == {"public"}
            authors = {item["author"]["id"] for item in explore if item["author"]}
            assert str(ids["zeynep"]) not in authors and str(ids["burak"]) not in authors
            await sweep.pages("/feed/explore", as_user="ayse", limit=50)
            await sweep.pages("/feed", as_user="ayse", limit=50)
            await sweep.pages("/feed", as_user="mehmet", limit=50)
            for latitude, longitude in data.RAW_POINTS:
                body = await sweep.get(
                    "/map/observations", bbox=_bbox_around(latitude, longitude), zoom=13
                )
                assert body["mode"] == "points"
                for point in body["points"]:
                    assert point["species"]["scientific_name"] not in sensitive
                    assert point["location_visibility"] == "generalized"
            await sweep.get("/map/observations", bbox=TURKEY_BBOX, zoom=5)
            await sweep.get("/map/heatmap", bbox=TURKEY_BBOX, zoom=5)
            for key, user_id in ids.items():
                expected = {200, 404}
                await sweep.get(f"/users/{user_id}", expected=expected)
                await sweep.get(f"/users/{user_id}/posts", expected=expected)
                await sweep.get(f"/users/{user_id}/journal", expected=expected)
                await sweep.get(f"/users/{user_id}/journal/summary", expected=expected)
                await sweep.get(f"/users/{user_id}/journal", as_user="ayse", expected=expected)
                await sweep.get(f"/users/{user_id}/badges", expected=expected)
                if key == "zeynep":
                    # A private profile: only accepted followers see the journal.
                    await sweep.get(f"/users/{user_id}/journal", expected={404})
            for observation_id, public in observations.items():
                await sweep.get(
                    f"/observations/{observation_id}", expected={200} if public else {404}
                )
            for key in ("ayse", "mehmet"):
                conversations = await sweep.get("/messages/conversations", as_user=key)
                for conversation in conversations["items"]:
                    await sweep.pages(
                        f"/messages/conversations/{conversation['id']}/messages", as_user=key
                    )
                await sweep.get("/messages/sync", as_user=key)
                await sweep.pages("/notifications", as_user=key)
            await sweep.pages("/journal", as_user="zeynep")
    return sweep


async def test_the_seed_builds_the_designed_world_and_a_second_run_changes_nothing(
    api_settings: Settings,
    session: AsyncSession,
    flush_redis: None,
    record_property: Callable[[str, object], None],
) -> None:
    lines: list[str] = []
    first = await run_seed(api_settings, echo=lines.append)
    record_property("seed_seconds", round(first.seconds, 1))
    assert first.seconds <= SEED_BUDGET_SECONDS
    assert first.created["users"] == len(data.USERS)
    assert first.created["observations"] == len(data.OBSERVATIONS)
    assert first.created["comments"] == len(data.COMMENTS)
    assert first.created["likes"] == len(data.LIKES)
    assert first.created["messages"] == sum(len(item.messages) for item in data.CONVERSATIONS)
    assert dict(first.contest_states) == {
        "bahar-biyoblitz-2025": "archived (finalized)",
        "manisa-endemik-flora-haftasi-2026": "finished (finalized)",
        "agac-dostlari-haftasi": "finished",
        "kayac-ve-mineral-avi": "active",
        "kus-gocu-gozlem-haftasi": "scheduled",
        "karadeniz-orkideleri-sayimi": "draft",
    }
    output = "\n".join(lines)
    assert DEFAULT_SEED_PASSWORD in output
    for latitude, longitude in data.RAW_POINTS:
        assert_no_raw_location(output, latitude=latitude, longitude=longitude, altitude_m=None)

    await _assert_world(session, api_settings)
    before = await snapshot(session)

    again: list[str] = []
    second = await run_seed(api_settings, echo=again.append)
    assert not any(second.created.values()), second.created
    assert second.existing["observations"] == len(data.OBSERVATIONS)
    assert second.contest_states == first.contest_states
    after = await snapshot(session)
    assert after.tables == before.tables
    assert after.outbox_ids == before.outbox_ids
    assert after.refresh_tokens == before.refresh_tokens
    assert after.last_logins == before.last_logins

    sweep = await _sweep(api_settings, session)
    for latitude, longitude in data.RAW_POINTS:
        for label, body in sweep.bodies:
            try:
                assert_no_raw_location(
                    body, latitude=latitude, longitude=longitude, altitude_m=None
                )
            except AssertionError as exc:
                raise AssertionError(f"{label}: {exc}") from None
    redis = Redis.from_url(api_settings.redis.url)
    try:
        await assert_no_raw_location_in_redis(
            redis, data.RAW_POINTS, match=f"{api_settings.redis.key_prefix}:*"
        )
    finally:
        await redis.aclose()


async def test_a_run_cut_off_half_way_is_completed_by_the_next_one(
    api_settings: Settings,
    session: AsyncSession,
    flush_redis: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class SeedCrashError(RuntimeError):
        pass

    async def crash(self: object) -> None:
        raise SeedCrashError

    monkeypatch.setattr(runner._World, "reactions", crash)
    with pytest.raises(SeedCrashError):
        await run_seed(api_settings, echo=lambda _line: None)
    assert (await table_counts(session))["likes"] == 0
    monkeypatch.undo()

    report = await run_seed(api_settings, echo=lambda _line: None)
    assert report.created["likes"] == len(data.LIKES)
    assert report.created.get("observations", 0) == 0
    assert report.existing["comments"] == len(data.COMMENTS)
    counts = await table_counts(session)
    assert counts["observations"] == len(data.OBSERVATIONS)
    assert counts["comments"] == len(data.COMMENTS)
    await assert_profile_counters_consistent(session)
    await assert_post_counters_consistent(session)
