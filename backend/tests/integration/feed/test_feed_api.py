"""Feed API: hydrated items, visibility rules, snapshot paging and cursors, query
counts, privacy of responses and Redis, validation and the shared rate limit."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import h3
import httpx
import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.enums import ContentVisibility
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.feed.service import EXPLORE_CURSOR_SCOPE, HOME_CURSOR_SCOPE
from app.modules.settings.enums import ProfileVisibility
from app.modules.social.enums import FollowStatus, PostKind
from app.modules.species.service import SpeciesBrief
from tests.factories.auth import create_user
from tests.factories.feed import bulk_observation_posts
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.settings import set_user_settings
from tests.factories.social import block, bookmark, create_post, follow, like
from tests.factories.species import create_species
from tests.integration.feed.conftest import FeedWorld
from tests.integration.feed.helpers import (
    EXPLORE_API,
    FEED_API,
    fetch,
    item_ids,
    seed_timeline,
    share,
    snapshot_of,
)
from tests.privacy import RawPoint, assert_no_raw_location, assert_no_raw_location_in_redis


@pytest.fixture
async def species(session: AsyncSession) -> SpeciesBrief:
    return await create_species(
        session,
        category_code="tree",
        rarity_score=0.4,
        common_name_tr="Kizilcam",
        scientific_name="Pinus brutia",
    )


async def _follower_of(world: FeedWorld, author: User, **values: Any) -> User:
    viewer = await create_user(world.session, settings=world.security, **values)
    await follow(world.session, viewer.id, author.id)
    return viewer


@contextmanager
def _statements() -> Iterator[list[str]]:
    statements: list[str] = []

    def record(*args: Any) -> None:
        statements.append(str(args[2]))

    engine = db.engine.sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


# --- Items ----------------------------------------------------------------------------------------


async def test_the_home_feed_hydrates_followed_own_and_note_posts(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    author = await create_user(
        world.session, settings=world.security, username="ayse_feed", display_name="Ayşe"
    )
    viewer = await _follower_of(world, author)
    observation, followed = await share(
        world.session, world.deps, user_id=author.id, species_id=species.id
    )
    _, own = await share(world.session, world.deps, user_id=viewer.id, species_id=species.id)
    note = await create_post(world.session, author_id=author.id, body="Bugün yağmur var.")
    await like(world.session, viewer.id, followed)
    await bookmark(world.session, viewer.id, followed)

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert set(item_ids(response)) == {str(followed), str(own), str(note.id)}
    body = response.json()
    assert body["next_cursor"] is None
    items = {item["post"]["id"]: item for item in body["items"]}
    item = items[str(followed)]
    assert item["post"] == {
        "id": str(followed),
        "kind": "observation",
        "created_at": item["post"]["created_at"],
        "visibility": "public",
        "body": None,
        "like_count": 0,
        "comment_count": 0,
        "bookmark_count": 0,
        "liked_by_me": True,
        "bookmarked_by_me": True,
        # Phase 4 post card fields (the author's own status only for the author).
        "edited_at": None,
        "status": None,
        "moderation_reason": None,
    }
    assert item["media"] == []
    assert item["author"] == {
        "id": str(author.id),
        "username": "ayse_feed",
        "display_name": "Ayşe",
        "avatar_url": None,
    }
    shared = item["observation"]
    assert shared["id"] == str(observation.id)
    assert shared["species"] == {
        "id": str(species.id),
        "scientific_name": "Pinus brutia",
        "common_name_tr": "Kizilcam",
        "common_name_en": None,
        "category_code": "tree",
        "is_endemic": False,
        "is_protected": False,
        "is_location_sensitive": False,
    }
    assert shared["category_code"] == "tree"
    assert shared["media"] == {"thumb_url": None, "display_url": None}
    assert shared["location"]["visibility"] == "exact"
    assert shared["location"]["cell"]["resolution"] == observation.grid_resolution
    assert items[str(own)]["post"]["liked_by_me"] is False
    assert items[str(own)]["post"]["status"] == "published"
    assert items[str(note.id)]["observation"] is None
    assert items[str(note.id)]["post"]["kind"] == "note"
    assert items[str(note.id)]["post"]["body"] == "Bugün yağmur var."


async def test_followers_only_posts_reach_accepted_followers_only(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    author = await create_user(world.session, settings=world.security)
    follower = await _follower_of(world, author)
    pending = await create_user(world.session, settings=world.security)
    await follow(world.session, pending.id, author.id, status=FollowStatus.PENDING)
    stranger = await create_user(world.session, settings=world.security)
    for account in (author, follower, pending, stranger):
        await seed_timeline(world.redis, world.store.home(account.id).key)
    _, post_id = await share(
        world.session,
        world.deps,
        user_id=author.id,
        species_id=species.id,
        visibility=ContentVisibility.FOLLOWERS,
    )

    for viewer, visible in ((author, True), (follower, True), (pending, False), (stranger, False)):
        response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
        assert (str(post_id) in item_ids(response)) is visible, viewer.id
    anonymous = await fetch(client, EXPLORE_API, settings=api_settings)
    assert str(post_id) not in item_ids(anonymous)
    explore = await fetch(client, EXPLORE_API, settings=api_settings, viewer=follower)
    assert str(post_id) not in item_ids(explore)


async def test_a_private_post_is_never_shown_even_if_a_timeline_holds_it(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings
) -> None:
    author = await create_user(world.session, settings=world.security)
    viewer = await _follower_of(world, author)
    private = await create_post(
        world.session, author_id=author.id, visibility=ContentVisibility.PRIVATE
    )
    public = await create_post(world.session, author_id=author.id)
    home = world.store.home(viewer.id).key
    await world.redis.zadd(home, {str(private.id): 2, str(public.id): 1})

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert item_ids(response) == [str(public.id)]
    # Not publishable but not gone for good (Phase 4 10.1): dropped from the
    # timeline it was read from, never tombstoned.
    assert await world.redis.hget(world.store.post_key(private.id), "deleted") != b"1"
    assert str(private.id).encode() not in await world.redis.zrange(home, 0, -1)


async def test_blocked_inactive_and_non_viewable_authors_are_filtered(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    session, security = world.session, world.security
    viewer = await create_user(session, settings=security)
    visible = await create_user(session, settings=security)
    followers_profile = await create_user(session, settings=security)
    blocked_by_viewer = await create_user(session, settings=security)
    blocking_viewer = await create_user(session, settings=security)
    frozen = await create_user(session, settings=security, status=UserStatus.FROZEN)
    private_stranger = await create_user(session, settings=security)
    for author in (visible, followers_profile, blocked_by_viewer, blocking_viewer, frozen):
        await follow(session, viewer.id, author.id)
    await block(session, viewer.id, blocked_by_viewer.id)
    await block(session, blocking_viewer.id, viewer.id)
    await set_user_settings(
        session, followers_profile.id, profile_visibility=ProfileVisibility.FOLLOWERS
    )
    await set_user_settings(
        session, private_stranger.id, profile_visibility=ProfileVisibility.PRIVATE
    )
    posts: dict[uuid.UUID, str] = {}
    for author in (
        visible,
        followers_profile,
        blocked_by_viewer,
        blocking_viewer,
        frozen,
        private_stranger,
    ):
        _, post_id = await share(session, world.deps, user_id=author.id, species_id=species.id)
        posts[author.id] = str(post_id)

    home = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
    assert set(item_ids(home)) == {posts[visible.id], posts[followers_profile.id]}
    assert all(item["author"] is not None for item in home.json()["items"])

    anonymous = await fetch(client, EXPLORE_API, settings=api_settings)
    assert set(item_ids(anonymous)) == {
        posts[visible.id],
        posts[blocked_by_viewer.id],
        posts[blocking_viewer.id],
    }

    explore = await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer)
    assert set(item_ids(explore)) == {posts[visible.id], posts[followers_profile.id]}


# --- Snapshots and cursors ------------------------------------------------------------------------


async def _paged_author(world: FeedWorld, species: SpeciesBrief, count: int) -> tuple[User, User]:
    author = await create_user(world.session, settings=world.security)
    viewer = await _follower_of(world, author)
    await bulk_observation_posts(
        world.session, author_ids=[author.id], species_ids=[species.id], posts_per_author=count
    )
    return author, viewer


async def test_pages_follow_the_snapshot_until_it_is_exhausted(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    author, viewer = await _paged_author(world, species, 7)

    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=3)
    cursor = first.json()["next_cursor"]
    snapshot_id, offset = snapshot_of(api_settings, cursor, HOME_CURSOR_SCOPE)
    assert offset == 3
    # A post shared after the first page does not shift the later pages.
    _, late = await share(world.session, world.deps, user_id=author.id, species_id=species.id)
    second = await fetch(
        client, FEED_API, settings=api_settings, viewer=viewer, limit=3, cursor=cursor
    )
    third = await fetch(
        client,
        FEED_API,
        settings=api_settings,
        viewer=viewer,
        limit=3,
        cursor=second.json()["next_cursor"],
    )

    pages = [item_ids(first), item_ids(second), item_ids(third)]
    assert [len(page) for page in pages] == [3, 3, 1]
    assert third.json()["next_cursor"] is None
    seen = [post_id for page in pages for post_id in page]
    ranking = await world.store.snapshot_ranking(snapshot_id)
    assert seen == [str(post_id) for post_id in ranking]
    assert len(set(seen)) == 7
    assert str(late) not in seen
    assert await world.store.snapshot_meta(snapshot_id) == {
        "viewer": str(viewer.id),
        "kind": "home",
    }


async def test_an_expired_snapshot_answers_410(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    _, viewer = await _paged_author(world, species, 3)
    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=1)
    cursor = first.json()["next_cursor"]
    snapshot_id, _ = snapshot_of(api_settings, cursor, HOME_CURSOR_SCOPE)
    await world.redis.delete(
        world.store.snapshot_key(snapshot_id), world.store.snapshot_meta_key(snapshot_id)
    )

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, cursor=cursor)

    assert response.status_code == 410
    assert response.json()["code"] == "feed_expired"


async def test_a_cursor_works_only_for_its_owner_and_endpoint(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    author, viewer = await _paged_author(world, species, 3)
    other = await _follower_of(world, author)
    home_cursor = (
        await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=1)
    ).json()["next_cursor"]
    explore_cursor = (
        await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer, limit=1)
    ).json()["next_cursor"]
    anonymous_cursor = (await fetch(client, EXPLORE_API, settings=api_settings, limit=1)).json()[
        "next_cursor"
    ]
    assert home_cursor and explore_cursor and anonymous_cursor

    attempts = [
        (FEED_API, other, home_cursor),
        (EXPLORE_API, viewer, home_cursor),
        (FEED_API, viewer, explore_cursor),
        (EXPLORE_API, other, explore_cursor),
        (EXPLORE_API, None, explore_cursor),
        (EXPLORE_API, viewer, anonymous_cursor),
        (FEED_API, viewer, home_cursor[:-2] + ("AA" if not home_cursor.endswith("AA") else "BB")),
    ]
    for path, caller, cursor in attempts:
        response = await fetch(client, path, settings=api_settings, viewer=caller, cursor=cursor)
        assert response.status_code == 422, (path, caller, response.text)
        assert response.json()["code"] == "invalid_cursor"

    for path, caller, cursor in (
        (FEED_API, viewer, home_cursor),
        (EXPLORE_API, viewer, explore_cursor),
        (EXPLORE_API, None, anonymous_cursor),
    ):
        response = await fetch(client, path, settings=api_settings, viewer=caller, cursor=cursor)
        assert response.status_code == 200, response.text


# --- Hydration cost -------------------------------------------------------------------------------


async def test_hydration_costs_the_same_queries_whatever_the_page_size(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    _, viewer = await _paged_author(world, species, 25)
    other_author = await create_user(world.session, settings=world.security)
    await follow(world.session, viewer.id, other_author.id)
    await bulk_observation_posts(
        world.session, author_ids=[other_author.id], species_ids=[species.id], posts_per_author=5
    )
    # Builds the timelines, the celebrity flags and the post metadata.
    warm = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=5)
    assert len(item_ids(warm)) == 5

    with _statements() as small:
        response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=5)
        assert len(item_ids(response)) == 5
    with _statements() as large:
        response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=20)
        assert len(item_ids(response)) == 20

    assert len(large) == len(small)
    assert len(large) <= 12, large


# --- Privacy --------------------------------------------------------------------------------------


async def test_responses_and_redis_hold_public_representations_only(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    author = await create_user(world.session, settings=world.security)
    viewer = await _follower_of(world, author)
    await share(world.session, world.deps, user_id=author.id, species_id=species.id, sensitive=True)
    near = h3.latlng_to_cell(SPIL_LATITUDE + 0.3, SPIL_LONGITUDE + 0.3, 7)

    responses = [
        await fetch(client, FEED_API, settings=api_settings, viewer=viewer, near=near),
        await fetch(client, EXPLORE_API, settings=api_settings, near=near),
        await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer, near=near),
    ]

    centre = h3.cell_to_latlng(h3.latlng_to_cell(SPIL_LATITUDE, SPIL_LONGITUDE, 6))
    for response in responses:
        (item,) = response.json()["items"]
        location = item["observation"]["location"]
        assert location["visibility"] == "generalized"
        assert location["cell"]["resolution"] == 6
        assert (location["latitude"], location["longitude"]) == pytest.approx(centre, abs=1e-9)
        assert location["public_altitude_m"] is None
        assert_no_raw_location(
            response.json(),
            latitude=SPIL_LATITUDE,
            longitude=SPIL_LONGITUDE,
            altitude_m=SPIL_ALTITUDE_M,
        )
    prefix = f"{api_settings.redis.key_prefix}:*"
    await assert_no_raw_location_in_redis(
        world.redis, [RawPoint(SPIL_LATITUDE, SPIL_LONGITUDE, SPIL_ALTITUDE_M)], match=prefix
    )
    # The client's position is never stored (only its resolution-4 ancestor keys
    # the shared anonymous ranking).
    for key in [key async for key in world.redis.scan_iter(match=prefix)]:
        assert near not in key.decode()
        kind = (await world.redis.type(key)).decode()
        if kind == "hash":
            values = await world.redis.hgetall(key)
            assert all(near not in value.decode() for value in values.values())
        elif kind == "string":
            assert near not in ((await world.redis.get(key)) or b"").decode()


# --- Validation and limits ------------------------------------------------------------------------


async def test_the_home_feed_needs_authentication(
    client: httpx.AsyncClient, api_settings: Settings
) -> None:
    response = await fetch(client, FEED_API, settings=api_settings)

    assert response.status_code == 401


async def test_an_empty_feed_has_no_cursor(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings
) -> None:
    viewer = await create_user(world.session, settings=world.security)

    for viewer_or_none in (viewer, None):
        path = FEED_API if viewer_or_none is not None else EXPLORE_API
        response = await fetch(client, path, settings=api_settings, viewer=viewer_or_none)
        assert response.json() == {"items": [], "next_cursor": None}


@pytest.mark.parametrize(
    "near",
    [
        "not-a-cell",
        "8f2830828052d25",
        "841ec91ffffffff",
        # Over-long values (padding included) are invalid cells, not a generic 422.
        " 872a1072bffffff ",
        "x" * 17,
    ],
)
async def test_an_invalid_near_cell_is_rejected(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, near: str
) -> None:
    viewer = await create_user(world.session, settings=world.security)

    for path, caller in ((FEED_API, viewer), (EXPLORE_API, None)):
        response = await fetch(client, path, settings=api_settings, viewer=caller, near=near)
        assert response.status_code == 422
        assert response.json()["code"] == "invalid_cell"


@pytest.mark.parametrize("feed_overrides", [{"page_size_default": 2, "page_size_max": 3}])
async def test_page_sizes_follow_the_settings(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    _, viewer = await _paged_author(world, species, 6)

    default = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
    lowered = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=50)
    too_large = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=101)

    assert len(item_ids(default)) == 2
    assert len(item_ids(lowered)) == 3
    assert too_large.status_code == 422


@pytest.mark.parametrize("feed_overrides", [{"requests_per_window": 2}])
async def test_feed_reads_share_the_feed_read_limit(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings
) -> None:
    viewer = await create_user(world.session, settings=world.security)

    statuses = [
        (await fetch(client, FEED_API, settings=api_settings, viewer=viewer)).status_code,
        (await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer)).status_code,
    ]
    limited = await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer)

    assert statuses == [200, 200]
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert int(limited.headers["Retry-After"]) >= 1


async def test_photo_posts_without_an_observation_are_feed_items(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings
) -> None:
    author = await create_user(world.session, settings=world.security)
    viewer = await _follower_of(world, author)
    photo = await create_post(world.session, author_id=author.id, kind=PostKind.PHOTO, body=None)

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    (item,) = response.json()["items"]
    assert item["post"]["id"] == str(photo.id)
    assert item["post"]["kind"] == "photo"
    assert item["observation"] is None
    cursor_free = await fetch(client, EXPLORE_API, settings=api_settings)
    assert item_ids(cursor_free) == [str(photo.id)]
    assert EXPLORE_CURSOR_SCOPE == "feed.explore"
