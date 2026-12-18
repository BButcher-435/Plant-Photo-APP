"""Read-path filters that only the read path can apply, and the home feed's candidates.

* Followers-only content: fan-out pushes it to accepted followers only, so a
  followers-only post reaches a non-follower's ranking only when the follow
  ended after the push (it stays in the home timeline) or when the
  observation became followers-only after a public share. The read path
  must hide it then, on the first page and on cursor pages.
* Authors: a cursor page and a reused anonymous explore snapshot are checked
  against the author's CURRENT state (blocks, account status, profile
  privacy), not the state at ranking time.
* Candidates: a thin home feed is topped up from explore up to
  ``feed.explore_fill_min``; ``candidate_limit`` and ``celebrity_candidates``
  bound what the home timeline and each followed celebrity contribute.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.observations.models import Observation
from app.modules.settings.enums import ProfileVisibility
from app.modules.social.enums import FollowStatus
from app.modules.social.models import Follow
from app.modules.species.service import SpeciesBrief
from tests.factories.auth import create_user
from tests.factories.feed import bulk_observation_posts
from tests.factories.settings import set_user_settings
from tests.factories.social import block, follow
from tests.factories.species import create_species
from tests.integration.feed.conftest import FeedWorld
from tests.integration.feed.helpers import (
    EXPLORE_API,
    FEED_API,
    fetch,
    item_ids,
    members,
    seed_timeline,
    share,
)


@pytest.fixture
async def species(session: AsyncSession) -> SpeciesBrief:
    return await create_species(session, category_code="flower", rarity_score=0.3)


async def _end_follow(
    session: AsyncSession, follower_id: uuid.UUID, followee_id: uuid.UUID, how: str
) -> None:
    """The follow is removed (unfollow) or no longer accepted (back to a request)."""
    where = (Follow.follower_id == follower_id, Follow.followee_id == followee_id)
    if how == "unfollowed":
        await session.execute(sa.delete(Follow).where(*where))
    else:
        await session.execute(
            sa.update(Follow).where(*where).values(status=FollowStatus.PENDING, accepted_at=None)
        )
    await session.commit()


async def _change_author(session: AsyncSession, viewer: User, author: User, change: str) -> None:
    if change == "blocked_by_viewer":
        await block(session, viewer.id, author.id)
    elif change == "blocking_viewer":
        await block(session, author.id, viewer.id)
    elif change == "frozen":
        await session.execute(
            sa.update(User).where(User.id == author.id).values(status=UserStatus.FROZEN)
        )
        await session.commit()
    elif change == "private_profile":
        await set_user_settings(session, author.id, profile_visibility=ProfileVisibility.PRIVATE)
    else:
        msg = f"unknown change {change}"
        raise ValueError(msg)


# --- Followers-only content -----------------------------------------------------------------------


@pytest.mark.parametrize("how", ["unfollowed", "pending"])
async def test_a_followers_only_post_is_hidden_once_the_follow_ends(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    how: str,
) -> None:
    author = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    await follow(world.session, viewer.id, author.id)
    home = world.store.home(viewer.id).key
    await seed_timeline(world.redis, home)
    _, followers_only = await share(
        world.session,
        world.deps,
        user_id=author.id,
        species_id=species.id,
        visibility=ContentVisibility.FOLLOWERS,
    )
    _, public = await share(world.session, world.deps, user_id=author.id, species_id=species.id)
    # Fan-out pushed both to the (accepted) follower's home timeline.
    assert {str(followers_only), str(public)} <= set(await members(world.redis, home))
    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=1)
    assert item_ids(first) == [str(public)]
    cursor = first.json()["next_cursor"]
    assert cursor is not None

    await _end_follow(world.session, viewer.id, author.id, how)
    rest = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, cursor=cursor)
    fresh = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    # The ranking made while the follow was accepted holds the post: the read
    # filter hides it. The fresh ranking removes it from the home timeline (its
    # only source, and its author is no accepted followee any more: Phase 4 10.1
    # lazy clean-up); the public post still comes from the explore top-up.
    assert str(followers_only) not in item_ids(rest)
    assert item_ids(fresh) == [str(public)]
    assert str(followers_only) not in await members(world.redis, home)


async def test_a_post_whose_observation_became_followers_only_is_hidden_from_non_followers(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    author = await create_user(world.session, settings=world.security)
    follower = await create_user(world.session, settings=world.security)
    await follow(world.session, follower.id, author.id)
    stranger = await create_user(world.session, settings=world.security)
    observation, post_id = await share(
        world.session, world.deps, user_id=author.id, species_id=species.id
    )
    # The stranger's home feed is topped up from explore, which holds the public post.
    before = await fetch(client, FEED_API, settings=api_settings, viewer=stranger)
    assert item_ids(before) == [str(post_id)]

    await world.session.execute(
        sa.update(Observation)
        .where(Observation.id == observation.id)
        .values(visibility=ContentVisibility.FOLLOWERS)
    )
    await world.session.commit()

    # Redis still says public; PostgreSQL (followers-only) decides.
    stranger_home = await fetch(client, FEED_API, settings=api_settings, viewer=stranger)
    anonymous = await fetch(client, EXPLORE_API, settings=api_settings)
    follower_home = await fetch(client, FEED_API, settings=api_settings, viewer=follower)
    author_home = await fetch(client, FEED_API, settings=api_settings, viewer=author)
    assert item_ids(stranger_home) == []
    assert item_ids(anonymous) == []
    assert item_ids(follower_home) == [str(post_id)]
    assert item_ids(author_home) == [str(post_id)]


# --- Authors are checked on every page -----------------------------------------------------------


@pytest.mark.parametrize("change", ["blocked_by_viewer", "blocking_viewer", "frozen"])
async def test_a_cursor_page_checks_the_authors_current_state(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    change: str,
) -> None:
    viewer = await create_user(world.session, settings=world.security)
    changed = await create_user(world.session, settings=world.security)
    kept = await create_user(world.session, settings=world.security)
    for author in (changed, kept):
        await follow(world.session, viewer.id, author.id)
    changed_posts = [
        (await share(world.session, world.deps, user_id=changed.id, species_id=species.id))[1]
        for _ in range(2)
    ]
    _, kept_post = await share(world.session, world.deps, user_id=kept.id, species_id=species.id)
    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=1)
    assert item_ids(first) == [str(kept_post)]
    cursor = first.json()["next_cursor"]
    assert cursor is not None

    await _change_author(world.session, viewer, changed, change)
    rest = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, cursor=cursor)

    # Ranked while the author was visible; the cursor page checks again.
    assert not {str(post_id) for post_id in changed_posts} & set(item_ids(rest))


@pytest.mark.parametrize("change", ["frozen", "private_profile"])
async def test_a_reused_anonymous_explore_ranking_checks_the_authors_current_state(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    change: str,
) -> None:
    changed = await create_user(world.session, settings=world.security)
    kept = await create_user(world.session, settings=world.security)
    _, changed_post = await share(
        world.session, world.deps, user_id=changed.id, species_id=species.id
    )
    _, kept_post = await share(world.session, world.deps, user_id=kept.id, species_id=species.id)
    first = await fetch(client, EXPLORE_API, settings=api_settings)
    assert set(item_ids(first)) == {str(changed_post), str(kept_post)}
    shared = await world.store.shared_explore_snapshot(None)
    assert shared is not None

    await _change_author(world.session, kept, changed, change)
    second = await fetch(client, EXPLORE_API, settings=api_settings)

    # The shared ranking is reused within its TTL, but the authors are checked again.
    assert await world.store.shared_explore_snapshot(None) == shared
    assert item_ids(second) == [str(kept_post)]


# --- Home feed candidates -------------------------------------------------------------------------


async def test_a_viewer_who_follows_nobody_gets_explore_posts_in_the_home_feed(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    stranger = await create_user(world.session, settings=world.security)
    public = [
        (await share(world.session, world.deps, user_id=stranger.id, species_id=species.id))[1]
        for _ in range(2)
    ]
    await share(
        world.session,
        world.deps,
        user_id=stranger.id,
        species_id=species.id,
        visibility=ContentVisibility.FOLLOWERS,
    )
    viewer = await create_user(world.session, settings=world.security)

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert set(item_ids(response)) == {str(post_id) for post_id in public}
    # They came from explore: the viewer's own home timeline holds none of them.
    assert not set(await members(world.redis, world.store.home(viewer.id).key)) & {
        str(post_id) for post_id in public
    }


@pytest.mark.parametrize("feed_overrides", [{"explore_fill_min": 3}])
async def test_the_explore_top_up_stops_at_explore_fill_min(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    followed = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    await follow(world.session, viewer.id, followed.id)
    _, own_post = await share(world.session, world.deps, user_id=followed.id, species_id=species.id)
    stranger = await create_user(world.session, settings=world.security)
    stranger_posts = [
        (await share(world.session, world.deps, user_id=stranger.id, species_id=species.id))[1]
        for _ in range(4)
    ]

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    # One home candidate, topped up with the two newest explore posts (three in all).
    assert set(item_ids(response)) == {
        str(own_post),
        str(stranger_posts[3]),
        str(stranger_posts[2]),
    }


@pytest.mark.parametrize("feed_overrides", [{"explore_fill_min": 0}])
async def test_no_explore_top_up_when_explore_fill_min_is_zero(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    stranger = await create_user(world.session, settings=world.security)
    await share(world.session, world.deps, user_id=stranger.id, species_id=species.id)
    viewer = await create_user(world.session, settings=world.security)

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert response.json() == {"items": [], "next_cursor": None}


@pytest.mark.parametrize("feed_overrides", [{"candidate_limit": 20, "explore_fill_min": 0}])
async def test_candidate_limit_bounds_the_home_timeline_candidates(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    author = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    await follow(world.session, viewer.id, author.id)
    seeded = await bulk_observation_posts(
        world.session, author_ids=[author.id], species_ids=[species.id], posts_per_author=25
    )

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=50)

    assert response.json()["next_cursor"] is None
    assert set(item_ids(response)) == {str(post.post_id) for post in seeded[:20]}


@pytest.mark.parametrize(
    "feed_overrides",
    [{"celebrity_follower_threshold": 2, "celebrity_candidates": 3, "explore_fill_min": 0}],
)
async def test_a_followed_celebrity_contributes_its_newest_posts_only(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    celebrity = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    other = await create_user(world.session, settings=world.security)
    for follower in (viewer, other):
        await follow(world.session, follower.id, celebrity.id)
    # The viewer's home timeline exists (celebrities are pulled, never pushed into it).
    await seed_timeline(world.redis, world.store.home(viewer.id).key)
    seeded = await bulk_observation_posts(
        world.session, author_ids=[celebrity.id], species_ids=[species.id], posts_per_author=5
    )

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=50)

    assert set(item_ids(response)) == {str(post.post_id) for post in seeded[:3]}
    assert await world.store.celebrity_flags([celebrity.id]) == {celebrity.id: True}
