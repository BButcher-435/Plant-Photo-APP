"""``PATCH /observations/{id}`` and the ``observation.visibility_changed`` projections (9.5, 9.7).

A verified observation feeds the journal, the heatmap, contest entries, a
share post in the feed and a public photo. Changing its content or location
visibility records ``observation.visibility_changed``; the agenda, map,
contests and feed consumers re-read the committed observation, so every
projection converges to it whatever order the deliveries arrive in.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import create_engine
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.redis import redis_manager
from app.core.storage import Bucket
from app.events.models import OutboxEvent
from app.events.outbox import record_event
from app.events.publisher import build_envelope
from app.modules.agenda import consumers as agenda_consumers
from app.modules.agenda.models import JournalEntry
from app.modules.auth.models import User
from app.modules.contests import consumers as contest_consumers
from app.modules.contests.enums import ContestStatus, EntryStatus
from app.modules.contests.models import ContestEntry, ContestParticipant
from app.modules.feed import consumers as feed_consumers
from app.modules.feed.timeline import TimelineStore
from app.modules.map import consumers as map_consumers
from app.modules.media.models import MediaAsset
from app.modules.observations import service as observations_service
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from app.modules.observations.verification.pipeline import (
    HandlingResult,
    VerificationDeps,
    handle_observation_submitted,
)
from app.modules.observations.verification.rules import MediaFacts, Prediction
from app.modules.social.models import Post
from tests.factories.auth import create_user
from tests.factories.contests import add_participant, create_contest
from tests.factories.events import verified_event
from tests.factories.map import contribution_ids
from tests.factories.media import create_processed_media
from tests.factories.observations import (
    SPIL_ALTITUDE_M,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
    create_observation,
)
from tests.factories.social import follow
from tests.factories.species import MANISA_HABITAT_WKT, create_species
from tests.factories.verification import create_submission
from tests.integration.settings.helpers import API, drain, headers, outbox_payloads
from tests.locks import backend_pid, wait_until_blocked
from tests.privacy import assert_no_raw_location

# Around Spil Dagi (Manisa): the region of the regional contest.
MANISA_REGION = "MULTIPOLYGON(((27.0 38.3, 27.9 38.3, 27.9 38.9, 27.0 38.9, 27.0 38.3)))"


@dataclass(frozen=True, slots=True)
class Shared:
    owner: User
    follower: User
    stranger: User
    observation_id: uuid.UUID
    media_id: uuid.UUID
    post_id: uuid.UUID
    open_contest: uuid.UUID
    region_contest: uuid.UUID
    final_contest: uuid.UUID


def _store(settings: Settings) -> TimelineStore:
    return TimelineStore(
        redis_manager.client, key_prefix=redis_manager.key_prefix, settings=settings.feed
    )


async def _entries(session: AsyncSession, observation_id: uuid.UUID) -> set[uuid.UUID]:
    rows = await session.scalars(
        sa.select(ContestEntry.contest_id).where(ContestEntry.observation_id == observation_id)
    )
    return set(rows)


async def _score(session: AsyncSession, contest_id: uuid.UUID, user_id: uuid.UUID) -> float:
    score = await session.scalar(
        sa.select(ContestParticipant.score).where(
            ContestParticipant.contest_id == contest_id, ContestParticipant.user_id == user_id
        )
    )
    return float(score or 0.0)


async def _journal_visibility(session: AsyncSession, observation_id: uuid.UUID) -> str | None:
    value: str | None = await session.scalar(
        sa.select(JournalEntry.visibility).where(JournalEntry.observation_id == observation_id)
    )
    return value


async def _variant_buckets(session: AsyncSession, media_id: uuid.UUID) -> set[str]:
    variants: dict[str, Any] = (
        await session.scalar(sa.select(MediaAsset.variants).where(MediaAsset.id == media_id))
    ) or {}
    return {value["bucket"] for value in variants.values()}


async def _in_explore(redis: Redis, settings: Settings, post_id: uuid.UUID) -> bool:
    key = _store(settings).explore().key
    return await redis.zscore(key, str(post_id)) is not None


async def _patch(
    client: httpx.AsyncClient,
    settings: Settings,
    owner: User,
    observation_id: uuid.UUID,
    body: dict[str, Any],
) -> httpx.Response:
    return await client.patch(
        f"{API}/observations/{observation_id}", json=body, headers=headers(settings, owner)
    )


@pytest.fixture
async def shared(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> Shared:
    owner = await create_user(session, settings=api_settings.security)
    follower = await create_user(session, settings=api_settings.security)
    stranger = await create_user(session, settings=api_settings.security)
    owner_id, follower_id = owner.id, follower.id
    await follow(session, follower_id, owner_id)
    species = await create_species(session)
    processed = await create_processed_media(
        session, owner_id=owner_id, seed=11, visibility=ContentVisibility.PUBLIC
    )
    observed_at = datetime.now(UTC) - timedelta(days=1)
    observation = await create_observation(
        session,
        user_id=owner_id,
        media_id=processed.media_id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        is_location_sensitive=False,
        requested=LocationVisibility.GENERALIZED,
        observed_at=observed_at,
    )
    window = {
        "starts_at": observed_at - timedelta(days=3),
        "ends_at": observed_at + timedelta(days=5),
    }
    open_contest = await create_contest(session, **window)
    region_contest = await create_contest(session, region_wkt=MANISA_REGION, **window)
    final_contest = await create_contest(
        session, status=ContestStatus.FINISHED, finalized_at=datetime.now(UTC), **window
    )
    for contest in (open_contest, region_contest, final_contest):
        await add_participant(session, contest_id=contest.id, user_id=owner_id)
    session.add(
        ContestEntry(
            contest_id=final_contest.id,
            user_id=owner_id,
            observation_id=observation.id,
            species_id=species.id,
            status=EntryStatus.COUNTED,
            points=1.0,
        )
    )
    # Fan-out writes only timelines that exist: the follower's home and the
    # explore timeline are built (non-empty) before the observation is verified.
    for author in (follower, stranger):
        note = await client.post(
            f"{API}/posts",
            json={"kind": "note", "body": "Sabah sisinde yürüyüş."},
            headers=headers(api_settings, author),
        )
        assert note.status_code == 201, note.text
    await drain(api_settings)
    assert (await client.get(f"{API}/feed", headers=headers(api_settings, follower))).is_success
    assert (await client.get(f"{API}/feed/explore")).is_success
    record_event(session, verified_event(observation))
    await session.commit()
    await drain(api_settings)
    post_id = await session.scalar(sa.select(Post.id).where(Post.observation_id == observation.id))
    assert post_id is not None
    return Shared(
        owner=owner,
        follower=follower,
        stranger=stranger,
        observation_id=observation.id,
        media_id=processed.media_id,
        post_id=post_id,
        open_contest=open_contest.id,
        region_contest=region_contest.id,
        final_contest=final_contest.id,
    )


async def test_the_starting_point_feeds_every_projection(
    session: AsyncSession, api_settings: Settings, shared: Shared, redis: Redis
) -> None:
    assert await _journal_visibility(session, shared.observation_id) == "public"
    assert shared.observation_id in await contribution_ids(session)
    assert await _entries(session, shared.observation_id) == {
        shared.open_contest,
        shared.region_contest,
        shared.final_contest,
    }
    assert await _in_explore(redis, api_settings, shared.post_id)
    assert await _variant_buckets(session, shared.media_id) == {Bucket.PUBLIC.value}


async def test_going_private_withdraws_the_observation_from_every_projection(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    shared: Shared,
    redis: Redis,
) -> None:
    response = await _patch(
        client,
        api_settings,
        shared.owner,
        shared.observation_id,
        {"visibility": "private"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["visibility"] == "private"
    assert_no_raw_location(
        body, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )
    events = await outbox_payloads(session, "observation.visibility_changed")
    assert [event["observation_id"] for event in events] == [str(shared.observation_id)]
    # The photo moved private right after the commit.
    assert await _variant_buckets(session, shared.media_id) == {Bucket.ORIGINALS.value}

    await drain(api_settings)

    assert await _journal_visibility(session, shared.observation_id) == "private"
    assert shared.observation_id not in await contribution_ids(session)
    assert await _entries(session, shared.observation_id) == {shared.final_contest}
    assert await _score(session, shared.open_contest, shared.owner.id) == 0.0
    assert not await _in_explore(redis, api_settings, shared.post_id)
    post = await client.get(
        f"{API}/posts/{shared.post_id}", headers=headers(api_settings, shared.follower)
    )
    assert post.status_code == 404


async def test_followers_only_leaves_explore_but_stays_with_followers_and_comes_back(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    shared: Shared,
    redis: Redis,
) -> None:
    home = _store(api_settings).home(shared.follower.id).key

    narrowed = await _patch(
        client, api_settings, shared.owner, shared.observation_id, {"visibility": "followers"}
    )
    await drain(api_settings)

    assert narrowed.status_code == 200
    assert not await _in_explore(redis, api_settings, shared.post_id)
    assert await redis.zscore(home, str(shared.post_id)) is not None
    assert await _journal_visibility(session, shared.observation_id) == "followers"
    assert shared.observation_id not in await contribution_ids(session)
    follower_view = await client.get(
        f"{API}/observations/{shared.observation_id}",
        headers=headers(api_settings, shared.follower),
    )
    stranger_view = await client.get(
        f"{API}/observations/{shared.observation_id}",
        headers=headers(api_settings, shared.stranger),
    )
    assert follower_view.status_code == 200
    assert stranger_view.status_code == 404

    widened = await _patch(
        client, api_settings, shared.owner, shared.observation_id, {"visibility": "public"}
    )
    await drain(api_settings)

    assert widened.status_code == 200
    assert await _in_explore(redis, api_settings, shared.post_id)
    assert await _journal_visibility(session, shared.observation_id) == "public"
    assert shared.observation_id in await contribution_ids(session)
    assert await _entries(session, shared.observation_id) == {
        shared.open_contest,
        shared.region_contest,
        shared.final_contest,
    }
    assert await _variant_buckets(session, shared.media_id) == {Bucket.PUBLIC.value}


async def test_a_hidden_location_leaves_the_map_the_region_contest_and_redis(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    shared: Shared,
    redis: Redis,
) -> None:
    post_key = _store(api_settings).post_key(shared.post_id)
    assert await redis.hget(post_key, "lat") is not None

    response = await _patch(
        client,
        api_settings,
        shared.owner,
        shared.observation_id,
        {"location_visibility": "hidden"},
    )
    await drain(api_settings)

    assert response.status_code == 200
    location = response.json()["location"]
    assert location["visibility"] == "hidden"
    assert location["latitude"] is None
    assert response.json()["requested_location_visibility"] == "hidden"
    assert shared.observation_id not in await contribution_ids(session)
    assert await _entries(session, shared.observation_id) == {
        shared.open_contest,
        shared.final_contest,
    }
    stored = await redis.hgetall(post_key)
    assert b"lat" not in stored
    assert b"lon" not in stored
    assert await _in_explore(redis, api_settings, shared.post_id)


async def test_events_delivered_in_reverse_order_converge_to_the_committed_state(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    shared: Shared,
    redis: Redis,
) -> None:
    for visibility in ("private", "public"):
        response = await _patch(
            client,
            api_settings,
            shared.owner,
            shared.observation_id,
            {"visibility": visibility},
        )
        assert response.status_code == 200
    rows = list(
        await session.scalars(
            sa.select(OutboxEvent)
            .where(OutboxEvent.event_type == "observation.visibility_changed")
            .order_by(OutboxEvent.occurred_at, OutboxEvent.id)
        )
    )
    assert len(rows) == 2
    envelopes = [build_envelope(row) for row in reversed(rows)]
    handlers = (
        lambda envelope: agenda_consumers.handle(
            envelope, deps=agenda_consumers.build_deps(api_settings)
        ),
        lambda envelope: map_consumers.handle(
            envelope, deps=map_consumers.build_deps(api_settings)
        ),
        lambda envelope: contest_consumers.handle(
            envelope, deps=contest_consumers.build_deps(api_settings)
        ),
        lambda envelope: feed_consumers.handle(
            envelope, deps=feed_consumers.build_deps(api_settings)
        ),
    )

    for envelope in envelopes:
        for handler in handlers:
            await handler(envelope)
    await drain(api_settings)

    assert await _journal_visibility(session, shared.observation_id) == "public"
    assert shared.observation_id in await contribution_ids(session)
    assert await _entries(session, shared.observation_id) == {
        shared.open_contest,
        shared.region_contest,
        shared.final_contest,
    }
    assert await _in_explore(redis, api_settings, shared.post_id)


class _GatedClassifier:
    """The mock classifier's answer (the suggested species), given only once released.

    ``called`` is set when the verifier asks: its claim (``pending`` ->
    ``processing``) has committed and no transaction of it holds the row.
    """

    name = "gated"
    version = "1"

    def __init__(self) -> None:
        self.called = asyncio.Event()
        self.release = asyncio.Event()

    async def predict(
        self,
        media: MediaFacts,
        *,
        category_code: str | None,
        suggested_species_id: uuid.UUID | None,
        top_k: int,
    ) -> list[Prediction]:
        self.called.set()
        await self.release.wait()
        assert suggested_species_id is not None
        return [Prediction(suggested_species_id, None, 0.9)]


@pytest.fixture
async def locker(worker_resources: Settings) -> AsyncIterator[AsyncSession]:
    """A session on its own connection, to hold the observation row while the verifier waits."""
    engine = create_engine(
        worker_resources.database, application_name="circuif-tests-locker", null_pool=True
    )
    try:
        async with AsyncSession(engine, expire_on_commit=False, autoflush=False) as active:
            yield active
    finally:
        await engine.dispose()


async def test_a_concurrent_verification_sees_the_committed_patch(
    session: AsyncSession, worker_resources: Settings, locker: AsyncSession
) -> None:
    """The real finalisation (``handle_observation_submitted``) waits for the PATCH's row
    lock and builds on the committed choice: a hidden location stays hidden."""
    owner = await create_user(session, settings=worker_resources.security)
    # Not location sensitive: verified alone, the requested exact point would be public.
    species = await create_species(
        session, habitat_wkt=MANISA_HABITAT_WKT, external_refs={"gbif_key": 3189405}
    )
    submission = await create_submission(
        session, user_id=owner.id, suggested=species, settings=worker_resources
    )
    classifier = _GatedClassifier()
    deps = VerificationDeps.create(worker_resources, classifier=classifier)
    verifier = asyncio.create_task(handle_observation_submitted(submission.envelope, deps=deps))
    await asyncio.wait_for(classifier.called.wait(), timeout=10)

    patched = await observations_service.change_visibility(
        locker,
        submission.observation_id,
        user_id=owner.id,
        visibility=ContentVisibility.FOLLOWERS,
        location_visibility=LocationVisibility.HIDDEN,
        geo=worker_resources.geo,
        now=datetime.now(UTC),
    )
    assert patched.changed
    holder_pid = await backend_pid(locker)
    classifier.release.set()
    # The verifier's finalisation waits for the PATCH's row lock.
    await wait_until_blocked(session, verifier, holder_pid=holder_pid)
    await locker.commit()
    result = await asyncio.wait_for(verifier, timeout=30)

    assert result is HandlingResult.VERIFIED
    stored = (
        await session.scalars(
            sa.select(Observation)
            .where(Observation.id == submission.observation_id)
            .execution_options(populate_existing=True)
        )
    ).one()
    assert stored.status is ObservationStatus.VERIFIED
    assert stored.species_id == species.id
    assert stored.visibility is ContentVisibility.FOLLOWERS
    assert stored.requested_location_visibility is LocationVisibility.HIDDEN
    assert stored.location_visibility is LocationVisibility.HIDDEN
    assert stored.public_location is None
    assert stored.public_altitude_m is None
    # The verifier re-generalised from the committed request, as the PATCH did.
    assert (stored.generalized_grid_id, stored.grid_resolution) == (
        patched.observation.generalized_grid_id,
        patched.observation.grid_resolution,
    )
    events = [
        row.event_type
        for row in await session.scalars(
            sa.select(OutboxEvent)
            .where(OutboxEvent.aggregate_id == str(submission.observation_id))
            .order_by(OutboxEvent.occurred_at, OutboxEvent.id)
        )
    ]
    assert events == [
        "observation.submitted",
        "observation.visibility_changed",
        "observation.verified",
    ]


async def test_unknown_foreign_deleted_and_empty_changes_are_refused(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    owner = await create_user(session, settings=api_settings.security)
    other = await create_user(session, settings=api_settings.security)
    live = await create_observation(session, user_id=owner.id)
    deleted = await create_observation(session, user_id=owner.id, deleted=True)
    owner_auth = headers(api_settings, owner)

    foreign = await client.patch(
        f"{API}/observations/{live.id}",
        json={"visibility": "private"},
        headers=headers(api_settings, other),
    )
    gone = await client.patch(
        f"{API}/observations/{deleted.id}", json={"visibility": "private"}, headers=owner_auth
    )
    unknown = await client.patch(
        f"{API}/observations/{uuid.uuid4()}", json={"visibility": "private"}, headers=owner_auth
    )
    empty = await client.patch(f"{API}/observations/{live.id}", json={}, headers=owner_auth)
    null = await client.patch(
        f"{API}/observations/{live.id}", json={"visibility": None}, headers=owner_auth
    )

    for response in (foreign, gone, unknown):
        assert response.status_code == 404
        assert response.json()["code"] == "observation_not_found"
    assert empty.status_code == 422
    assert empty.json()["code"] == "empty_update"
    assert null.status_code == 422
    assert await outbox_payloads(session, "observation.visibility_changed") == []


async def test_an_unchanged_request_records_nothing_and_a_sensitive_point_stays_generalized(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    owner = await create_user(session, settings=api_settings.security)
    sensitive = await create_observation(
        session,
        user_id=owner.id,
        requested=LocationVisibility.GENERALIZED,
        is_location_sensitive=True,
    )
    auth = headers(api_settings, owner)

    same = await client.patch(
        f"{API}/observations/{sensitive.id}",
        json={"visibility": "public", "location_visibility": "generalized"},
        headers=auth,
    )
    exact = await client.patch(
        f"{API}/observations/{sensitive.id}", json={"location_visibility": "exact"}, headers=auth
    )

    assert same.status_code == 200
    assert exact.status_code == 200
    assert exact.json()["requested_location_visibility"] == "exact"
    assert exact.json()["location"]["visibility"] == "generalized"
    assert_no_raw_location(
        exact.json(), latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )
    assert len(await outbox_payloads(session, "observation.visibility_changed")) == 1


@pytest.mark.parametrize(
    "observation_overrides", [{"write_limit": {"limit": 2, "window_seconds": 3600}}]
)
async def test_the_patch_shares_the_observation_write_limiter(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    owner = await create_user(session, settings=api_settings.security)
    observation = await create_observation(session, user_id=owner.id)
    auth = headers(api_settings, owner)

    answers = [
        await client.patch(
            f"{API}/observations/{observation.id}", json={"visibility": value}, headers=auth
        )
        for value in ("followers", "public", "private")
    ]

    assert [answer.status_code for answer in answers] == [200, 200, 429]
    assert int(answers[2].headers["Retry-After"]) >= 1
    stored = await session.scalar(
        sa.select(Observation.visibility).where(Observation.id == observation.id)
    )
    assert stored is ContentVisibility.PUBLIC
    deleted = await client.delete(f"{API}/observations/{observation.id}", headers=auth)
    assert deleted.status_code == 204
