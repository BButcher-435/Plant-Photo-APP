"""The Manisa "Anemon lalesi" scenario continued: everything a verification sets off.

Design contract (Phase 3) sections 13 and 15.12, spec section 4: once the
Anemone is verified, ``observation.verified`` reaches the discovery journal,
the feed fan-out, the heatmap, the badge engine, the contests and the
notifications, idempotently, and deleting the observation takes every
projection back (achievements persist).

* The full flow (marker ``slow``) runs a real Celery worker process (solo
  pool, the production command) that consumes every queue of
  ``WORKER_QUEUE_NAMES`` on the test vhost, without beat: the API kicks the
  relay after its commits, the verification pipeline and the badge engine
  kick it after theirs, and the contest lifecycle is called directly where
  the beat would call it. A follower and contest participants exist; the
  observer submits the Anemone (sensitive, endemic) inside the active
  contest's region and window. Within 10 s of the verification every
  consumer has done its work (asserted and reported as the JUnit test-suite
  property ``projections_after_verification_seconds``): a journal entry (first of its
  species), the post in the follower's existing home timeline with the res-6
  cell centre as its location, heatmap rows at resolutions 4-6 only and no
  map point, a counted contest entry and a leaderboard score of 1, the
  ``first_discovery`` and ``endemic_hunter`` badges and the
  ``observation_verified`` and ``badge_awarded`` notifications. Deleting the
  observation removes the journal entry, the post, the heatmap counts and
  the contest entry and score, while badges and notifications persist.
* Finalising the contest (marker ``slow``, real worker): the lifecycle run
  the beat would do finalises it, its ``contest.finalized`` is relayed after
  the lifecycle's own kick, the winner receives the prize and the contest
  badges and every participant is told their result.
* The duplicate revocation flow runs every worker in process
  (:class:`tests.integration.e2e.phase3.InProcessWorkers`): a later copy of
  the photo is verified first, the original goes to expert review with
  ``duplicate_conflict``, an expert approves the original through the
  review API, and the copy's ``observation.verification_revoked`` takes
  every projection of the copy back; its photo is private again.

Privacy (FOG-6, KVKK): every Phase 3 response of a scenario and everything
in Redis (every key and value of every type) are swept for the raw
coordinates (also rounded to 4-7 decimals), the GPS altitude, EXIF markers
and original upload keys.
"""

# Turkish names: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001, RUF002

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, cast

import h3
import pytest
from celery import Celery
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.storage import Bucket
from app.modules.contests.lifecycle import run_lifecycle
from app.modules.observations.enums import ObservationStatus, RejectionReason
from app.modules.observations.verification.pipeline import HandlingResult
from app.modules.social.enums import PostKind
from app.workers.celery_app import WORKER_QUEUE_NAMES, celery_app
from tests.factories.contests import create_contest
from tests.factories.observations import ISTANBUL_LATITUDE, ISTANBUL_LONGITUDE, create_observation
from tests.factories.social import create_post, follow
from tests.factories.species import MANISA_HABITAT_WKT, create_species
from tests.factories.verification import load_observation
from tests.integration.e2e.helpers import (
    SPIL,
    MobileUser,
    Platform,
    anemone_body,
    derivative_buckets,
    generalised_location,
    only_in,
    photo_at,
)
from tests.integration.e2e.phase3 import (
    CONTEST_STARTS_AT,
    DELETED_CONSUMERS,
    HEATMAP_RESOLUTIONS,
    REVOKED_CONSUMERS,
    VERIFIED_CONSUMERS,
    InProcessWorkers,
    ResponseLog,
    all_claimed,
    bbox_around,
    claimed_by,
    create_active_contest,
    heatmap_rows,
    make_flower_expert,
    make_moderator,
    outbox_event_ids,
    public_cell,
    purged_queues,
    share_post,
    timeline_store,
    wait_until,
)
from tests.integration.events.helpers import purged_queue
from tests.integration.workers.helpers import WorkerProcess, run_worker
from tests.privacy import assert_no_raw_location_in_redis

# Spec section 13 / FOG-1: every projection within 10 s of the verification.
PROJECTION_TARGET_SECONDS: Final = 10.0
# Upper bound of every wait, far above the targets, so a failure shows the worker log.
GIVE_UP_SECONDS: Final = 60.0
# The map and leaderboard caches of the API under test live 1 s (the defaults
# are 60-120 s and 5 s), so reads after a deletion see it once the TTL passed:
# the TTL is what bounds staleness in production too (contract 15.8, 15.10).
SHORT_CACHE_SECONDS: Final = 1
# Log events of a worker that failed to do its job.
WORKER_FAILURES: Final = (
    "Traceback",
    "raised unexpected",
    "task_rejected",
    "worker_runtime_init_failed",
    "outbox_relay_failed",
    "badge_relay_kick_failed",
    "contest_relay_kick_failed",
    "verification_task_failed",
)
EXPECTED_DISCOVERY_BADGES: Final = {"first_discovery", "endemic_hunter"}
SPIL_RAW: Final = (SPIL.latitude, SPIL.longitude, SPIL.altitude_m)


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    """Relay kicks on (the API asks the worker for a relay run after its commits),
    short map and leaderboard caches (see SHORT_CACHE_SECONDS)."""
    return api_settings.model_copy(
        update={
            "outbox": api_settings.outbox.model_copy(update={"kick_on_commit": True}),
            "map": api_settings.map.model_copy(
                update={
                    "heatmap_cache_seconds": SHORT_CACHE_SECONDS,
                    "points_cache_seconds": SHORT_CACHE_SECONDS,
                }
            ),
            "contests": api_settings.contests.model_copy(
                update={"leaderboard_cache_seconds": SHORT_CACHE_SECONDS}
            ),
        }
    )


@pytest.fixture
async def redis(api_settings: Settings) -> AsyncIterator[Redis]:
    client = Redis.from_url(api_settings.redis.url)
    try:
        yield client
    finally:
        await client.aclose()


def worker_environment(settings: Settings, broker_url: str) -> dict[str, str]:
    """What the worker needs beyond the inherited test environment: the session's buckets."""
    storage = settings.storage
    assert storage.endpoint_url is not None
    environment = {
        "CIRCUIF_BROKER__URL": broker_url,
        "CIRCUIF_STORAGE__ENDPOINT_URL": storage.endpoint_url,
        "CIRCUIF_STORAGE__REGION": storage.region,
        "CIRCUIF_STORAGE__ACCESS_KEY": storage.access_key.get_secret_value(),
        "CIRCUIF_STORAGE__SECRET_KEY": storage.secret_key.get_secret_value(),
        "CIRCUIF_STORAGE__ORIGINALS_BUCKET": storage.originals_bucket,
        "CIRCUIF_STORAGE__PUBLIC_BUCKET": storage.public_bucket,
        "CIRCUIF_STORAGE__MAX_UPLOAD_BYTES": str(storage.max_upload_bytes),
    }
    if storage.presign_endpoint_url is not None:
        environment["CIRCUIF_STORAGE__PRESIGN_ENDPOINT_URL"] = storage.presign_endpoint_url
    return environment


@pytest.fixture
def phase3_worker(
    api_settings: Settings, test_broker_url: str, tmp_path: Path
) -> Iterator[WorkerProcess]:
    """A solo-pool worker consuming every queue of WORKER_QUEUE_NAMES (emptied first: earlier
    tests of the vhost relayed events nobody consumed there)."""
    with ExitStack() as stack:
        for queue in WORKER_QUEUE_NAMES:
            stack.enter_context(purged_queue(test_broker_url, queue))
        yield stack.enter_context(
            run_worker(
                cast("Celery[Any]", celery_app),
                tmp_path,
                env=worker_environment(api_settings, test_broker_url),
                queues=WORKER_QUEUE_NAMES,
                pool="solo",
            )
        )


def assert_clean_worker_log(worker: WorkerProcess) -> None:
    """No failure, and nothing private, in the worker's log lines."""
    log = worker.log()
    for failure in WORKER_FAILURES:
        assert failure not in log, log
    for secret in ("ingested/", "uploads/", str(SPIL.latitude), str(SPIL.longitude)):
        assert secret not in log, secret


async def wait_for_worker(condition: Callable[[], Any], worker: WorkerProcess, what: str) -> float:
    """Poll ``condition`` while the worker runs; the seconds it took (fails with its log)."""

    async def holds() -> bool:
        assert worker.is_running(), worker.log()
        return bool(await condition())

    return await wait_until(holds, within=GIVE_UP_SECONDS, what=what, diagnostics=worker.log)


async def wait_for_verification(
    user: MobileUser, observation_id: uuid.UUID, worker: WorkerProcess
) -> None:
    async def verified() -> bool:
        current = await user.observation(observation_id)
        assert current.status_code == 200, current.text
        status = current.json()["status"]
        assert status in {"pending", "processing", "verified"}, (status, worker.log())
        return bool(status == "verified")

    await wait_for_worker(verified, worker, "the verification")


async def seed_veteran_post(session: AsyncSession, author_id: uuid.UUID) -> uuid.UUID:
    """A day-old public observation post (in Istanbul, far from the scenario) of an author
    the follower follows: it makes the follower's home timeline exist in Redis, so the
    fan-out pushes into it (fan-out writes only to existing timelines)."""
    tulip = await create_species(session, common_name_tr="Lale")
    observation = await create_observation(
        session,
        user_id=author_id,
        latitude=ISTANBUL_LATITUDE,
        longitude=ISTANBUL_LONGITUDE,
        altitude_m=None,
        is_location_sensitive=False,
        status=ObservationStatus.VERIFIED,
        species_id=tulip.id,
        visibility=ContentVisibility.PUBLIC,
        commit=False,
    )
    post = await create_post(
        session,
        author_id=author_id,
        kind=PostKind.OBSERVATION,
        body=None,
        observation_id=observation.id,
        created_at=datetime.now(UTC) - timedelta(days=1),
    )
    return post.id


def item_of(page: dict[str, Any], post_id: uuid.UUID) -> dict[str, Any] | None:
    found = [item for item in page["items"] if item["post"]["id"] == str(post_id)]
    return found[0] if found else None


def public_user(user: MobileUser, display_name: str | None = None) -> dict[str, Any]:
    return {
        "id": str(user.user_id),
        "username": user.username,
        "display_name": display_name,
        "avatar_url": None,
    }


# --- The full flow with a real worker -------------------------------------------------------


async def _assert_journal(
    responses: ResponseLog, observer: MobileUser, observation_id: uuid.UUID, anemone_id: uuid.UUID
) -> None:
    journal = await responses.get("/journal", viewer=observer)
    (entry,) = journal["items"]
    assert entry["observation_id"] == str(observation_id)
    assert entry["species"]["id"] == str(anemone_id)
    assert entry["category_code"] == "flower"
    assert entry["is_first_of_species"] is True
    assert entry["location"] == generalised_location(SPIL)
    summary = await responses.get("/journal/summary", viewer=observer)
    assert summary["totals"] == {
        "observations": 1,
        "unique_species": 1,
        "first_sightings": 1,
        "endemic_species": 1,
    }
    (flowers,) = summary["categories"]
    assert flowers["category_code"] == "flower"
    assert [tally["species"]["id"] for tally in flowers["species"]] == [str(anemone_id)]
    # The journal is public by default: an anonymous visitor sees the public entry.
    shown = await responses.get(f"/users/{observer.user_id}/journal", viewer=None)
    assert [item["observation_id"] for item in shown["items"]] == [str(observation_id)]


async def _assert_feed(
    responses: ResponseLog,
    redis: Redis,
    settings: Settings,
    *,
    observer: MobileUser,
    follower: MobileUser,
    reader: MobileUser,
    observation_id: uuid.UUID,
    post_id: uuid.UUID,
) -> None:
    store = timeline_store(settings, redis)
    # The fan-out pushed the post into the follower's existing home timeline.
    assert await redis.zscore(store.home(follower.user_id).key, str(post_id)) is not None
    assert await redis.zscore(store.explore().key, str(post_id)) is not None
    home = await responses.get("/feed", viewer=follower)
    item = item_of(home, post_id)
    assert item is not None, home
    assert item["post"]["kind"] == "observation"
    assert item["post"]["visibility"] == "public"
    assert item["author"] == public_user(observer, "Doğa Gözlemcisi")
    assert item["observation"]["id"] == str(observation_id)
    assert item["observation"]["category_code"] == "flower"
    # The public representation of a sensitive species: the res-6 cell centre.
    assert item["observation"]["location"] == generalised_location(SPIL)
    explore = await responses.get("/feed/explore", viewer=reader)
    assert item_of(explore, post_id) is not None, explore
    anonymous = await responses.get("/feed/explore", viewer=None)
    assert item_of(anonymous, post_id) is not None, anonymous


async def _assert_map(
    responses: ResponseLog, session: AsyncSession, anemone_id: uuid.UUID, observation_id: uuid.UUID
) -> None:
    cell = public_cell(SPIL)
    rows = await heatmap_rows(session, anemone_id)
    # Resolutions 4-6 only (never finer than the sensitive limit), sensitive, April.
    assert [
        (row.resolution, row.h3, row.month, row.observations, row.is_sensitive) for row in rows
    ] == [
        (resolution, h3.cell_to_parent(cell, resolution), 4, 1, True)
        for resolution in HEATMAP_RESOLUTIONS
    ]
    for resolution in HEATMAP_RESOLUTIONS:
        parent = h3.cell_to_parent(cell, resolution)
        heatmap = await responses.get(
            "/map/heatmap",
            viewer=None,
            bbox=bbox_around(parent),
            resolution=resolution,
            species_id=str(anemone_id),
        )
        assert heatmap["resolution"] == resolution
        assert [(item["h3"], item["count"]) for item in heatmap["cells"]] == [(parent, 1)]
        assert heatmap["max_count"] == 1
    # Finer than the sensitive limit is refused for everything.
    refused = await responses.get(
        "/map/heatmap", viewer=None, expected=422, bbox=bbox_around(cell), resolution=7
    )
    assert refused["code"] == "invalid_resolution"
    # A sensitive species never appears as a point, at any zoom, nor among recent observations.
    for zoom in (10, 16):
        points = await responses.get(
            "/map/observations",
            viewer=None,
            bbox=bbox_around(cell),
            zoom=zoom,
            species_id=str(anemone_id),
        )
        assert points in ({"mode": "points", "points": []}, {"mode": "clusters", "clusters": []})
    near = h3.latlng_to_cell(SPIL.latitude, SPIL.longitude, 7)
    recent = await responses.get("/map/recent", viewer=None, near=near)
    assert str(observation_id) not in {item["observation_id"] for item in recent["items"]}
    # "Discoverable here": only through its res-5 heatmap count, without a habitat flag.
    discoverable = await responses.get("/map/discoverable", viewer=None, near=near, month=4)
    (found,) = [item for item in discoverable["items"] if item["species"]["id"] == str(anemone_id)]
    assert found["nearby_observations"] == 1
    assert found["in_habitat"] is None


async def _assert_contest(
    responses: ResponseLog,
    *,
    slug: str,
    observer: MobileUser,
    rival: MobileUser,
    observation_id: uuid.UUID,
) -> None:
    detail = await responses.get(f"/contests/{slug}", viewer=observer)
    assert detail["participant_count"] == 2
    assert detail["me"] == {
        "joined": True,
        "score": 1.0,
        "entry_count": 1,
        "rank": 1,
        "is_winner": False,
    }
    board = await responses.get(f"/contests/{slug}/leaderboard", viewer=rival)
    assert board["finalized"] is False
    assert board["items"] == [
        {
            "rank": 1,
            "user": public_user(observer, "Doğa Gözlemcisi"),
            "score": 1.0,
            "entry_count": 1,
            "is_winner": False,
        },
        {"rank": 2, "user": public_user(rival), "score": 0.0, "entry_count": 0, "is_winner": False},
    ]
    assert board["me"]["rank"] == 2
    entries = await responses.get(f"/contests/{slug}/entries/mine", viewer=observer)
    (entry,) = entries["items"]
    assert entry["observation_id"] == str(observation_id)
    assert (entry["status"], entry["points"]) == ("counted", 1.0)
    assert entry["observation"]["location"] == generalised_location(SPIL)


async def _assert_badges_and_notifications(
    responses: ResponseLog,
    *,
    observer: MobileUser,
    follower: MobileUser,
    observation_id: uuid.UUID,
    anemone_id: uuid.UUID,
) -> None:
    mine = await responses.get("/badges/mine", viewer=observer)
    awarded = {award["badge"]["code"]: award for award in mine["items"]}
    assert set(awarded) == EXPECTED_DISCOVERY_BADGES
    assert all(award["contest"] is None for award in awarded.values())
    shown = await responses.get(f"/users/{observer.user_id}/badges", viewer=follower)
    assert {award["badge"]["code"] for award in shown["items"]} == EXPECTED_DISCOVERY_BADGES

    inbox = await responses.get("/notifications", viewer=observer)
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for notice in inbox["items"]:
        by_kind.setdefault(notice["kind"], []).append(notice["payload"])
    assert by_kind["observation_verified"] == [
        {"observation_id": str(observation_id), "species_id": str(anemone_id)}
    ]
    badge_payloads = by_kind["badge_awarded"]
    assert {payload["badge_code"] for payload in badge_payloads} == EXPECTED_DISCOVERY_BADGES
    assert {payload["user_badge_id"] for payload in badge_payloads} == {
        award["id"] for award in awarded.values()
    }
    assert set(by_kind) == {"observation_verified", "badge_awarded"}
    unread = await responses.get("/notifications/unread-count", viewer=observer)
    assert unread == {"count": 3}
    # Nothing about somebody else's observation reaches the follower's inbox.
    assert (await responses.get("/notifications", viewer=follower))["items"] == []


async def _assert_deletion_removed_projections(
    responses: ResponseLog,
    session: AsyncSession,
    redis: Redis,
    settings: Settings,
    *,
    slug: str,
    observer: MobileUser,
    follower: MobileUser,
    anemone_id: uuid.UUID,
    observation_id: uuid.UUID,
) -> None:
    journal = await responses.get("/journal", viewer=observer)
    assert journal["items"] == []
    summary = await responses.get("/journal/summary", viewer=observer)
    assert summary["totals"] == {
        "observations": 0,
        "unique_species": 0,
        "first_sightings": 0,
        "endemic_species": 0,
    }

    post = await share_post(session, observation_id)
    assert post is not None
    assert post.deleted_at is not None
    store = timeline_store(settings, redis)
    tombstone = await redis.hgetall(store.post_key(post.id))
    assert tombstone[b"deleted"] == b"1"
    assert await redis.zscore(store.home(follower.user_id).key, str(post.id)) is None
    assert await redis.zscore(store.explore().key, str(post.id)) is None
    assert item_of(await responses.get("/feed", viewer=follower), post.id) is None

    assert await heatmap_rows(session, anemone_id) == []
    cell = public_cell(SPIL)

    async def heatmap_empty() -> bool:
        heatmap = await responses.get(
            "/map/heatmap",
            viewer=None,
            bbox=bbox_around(cell),
            resolution=6,
            species_id=str(anemone_id),
        )
        return bool(heatmap["cells"] == [])

    await wait_until(heatmap_empty, within=5 * SHORT_CACHE_SECONDS, what="the heatmap TTL")

    detail = await responses.get(f"/contests/{slug}", viewer=observer)
    me = detail["me"]
    assert (me["joined"], me["score"], me["entry_count"], me["is_winner"]) == (True, 0.0, 0, False)
    entries = await responses.get(f"/contests/{slug}/entries/mine", viewer=observer)
    assert entries["items"] == []

    async def leaderboard_reset() -> bool:
        board = await responses.get(f"/contests/{slug}/leaderboard", viewer=None)
        return (
            all((item["score"], item["entry_count"]) == (0.0, 0) for item in board["items"])
            and len(board["items"]) == 2
        )

    await wait_until(leaderboard_reset, within=5 * SHORT_CACHE_SECONDS, what="the leaderboard TTL")

    # Achievements persist (documented decision), and so do delivered notifications.
    mine = await responses.get("/badges/mine", viewer=observer)
    assert {award["badge"]["code"] for award in mine["items"]} == EXPECTED_DISCOVERY_BADGES
    inbox = await responses.get("/notifications", viewer=observer)
    assert len(inbox["items"]) == 3


@dataclass(frozen=True, slots=True)
class FlowCast:
    """The people of the full flow and what was arranged for them."""

    observer: MobileUser
    follower: MobileUser
    rival: MobileUser
    slug: str
    veteran_post: uuid.UUID


async def _arrange_follower_and_contest(platform: Platform, responses: ResponseLog) -> FlowCast:
    """A follower with an existing home timeline, and an active contest the observer and a
    rival joined."""
    session = platform.session
    observer = await platform.register("observer", display_name="Doğa Gözlemcisi")
    follower = await platform.register("follower")
    rival = await platform.register("rival")
    veteran = await platform.register("veteran")
    moderator = await platform.register("moderator")
    await make_moderator(platform, moderator)

    # The follower follows the observer and a veteran with an older post: the first
    # read builds the follower's home timeline (the veteran's post only).
    veteran_post = await seed_veteran_post(session, veteran.user_id)
    await follow(session, follower.user_id, observer.user_id)
    await follow(session, follower.user_id, veteran.user_id)
    before = await responses.get("/feed", viewer=follower)
    assert [item["post"]["id"] for item in before["items"]] == [str(veteran_post)]
    # The rival's explore read builds the explore timeline.
    assert item_of(await responses.get("/feed/explore", viewer=rival), veteran_post) is not None

    slug = f"manisa-flora-{uuid.uuid4().hex[:8]}"
    await create_active_contest(
        platform, responses, moderator, slug=slug, ends_at=datetime.now(UTC) + timedelta(days=14)
    )
    for participant in (observer, rival):
        joined = await responses.post(f"/contests/{slug}/join", viewer=participant)
        assert (joined["joined"], joined["score"], joined["entry_count"]) == (True, 0.0, 0)
    return FlowCast(observer, follower, rival, slug, veteran_post)


async def submit_anemone(
    platform: Platform, observer: MobileUser, seed: int, worker: WorkerProcess
) -> uuid.UUID:
    """The observer photographs the Anemone at Spil Dağı in April (inside the contest's
    region and window); the worker verifies it. Returns the observation id."""
    media_id = await observer.upload_photo(platform.upload_to_presigned, photo_at(seed, SPIL))
    submitted = await observer.submit(anemone_body(media_id, platform.anemone, SPIL))
    assert submitted.status_code == 202, submitted.text
    observation_id = uuid.UUID(submitted.json()["id"])
    await wait_for_verification(observer, observation_id, worker)
    return observation_id


async def wait_for_projections(
    session: AsyncSession,
    worker: WorkerProcess,
    *,
    observation_id: uuid.UUID,
    observer_id: uuid.UUID,
    badge_events: int,
) -> float:
    """Wait until every consumer handled ``observation.verified`` and the notifications
    consumer every ``badge.awarded`` of the observer (relayed after the badge engine's own
    kick); returns the seconds it took."""
    (verified_event,) = await outbox_event_ids(
        session, aggregate_id=observation_id, event_type="observation.verified"
    )

    async def projected() -> bool:
        if await claimed_by(session, verified_event) != VERIFIED_CONSUMERS:
            return False
        awards = await outbox_event_ids(
            session, aggregate_id=observer_id, event_type="badge.awarded"
        )
        return len(awards) == badge_events and await all_claimed(
            session, awards, frozenset({"notifications"})
        )

    return await wait_for_worker(projected, worker, "every projection")


async def delete_and_wait(
    session: AsyncSession, worker: WorkerProcess, observer: MobileUser, observation_id: uuid.UUID
) -> float:
    """The observer deletes the observation; the seconds until every removal is done."""
    deleted = await observer.delete(observation_id)
    assert deleted.status_code == 204, deleted.text
    (deleted_event,) = await outbox_event_ids(
        session, aggregate_id=observation_id, event_type="observation.deleted"
    )

    async def removed() -> bool:
        return await claimed_by(session, deleted_event) == DELETED_CONSUMERS

    return await wait_for_worker(removed, worker, "every removal")


@pytest.mark.slow
async def test_the_verified_anemone_reaches_every_projection_and_its_deletion_removes_them(
    platform: Platform,
    phase3_worker: WorkerProcess,
    redis: Redis,
    record_testsuite_property: Callable[[str, object], None],
) -> None:
    session, settings, anemone = platform.session, platform.settings, platform.anemone
    responses = ResponseLog(platform.client)
    cast_ = await _arrange_follower_and_contest(platform, responses)
    observer = cast_.observer
    observation_id = await submit_anemone(platform, observer, 731, phase3_worker)

    elapsed = await wait_for_projections(
        session,
        phase3_worker,
        observation_id=observation_id,
        observer_id=observer.user_id,
        badge_events=2,
    )
    record_testsuite_property("projections_after_verification_seconds", round(elapsed, 3))
    print(f"\nPhase 3: every projection {elapsed:.3f} s after the verification")
    assert elapsed <= PROJECTION_TARGET_SECONDS, (elapsed, phase3_worker.log())

    post = await share_post(session, observation_id)
    assert post is not None
    assert post.deleted_at is None
    await _assert_journal(responses, observer, observation_id, anemone.id)
    await _assert_feed(
        responses,
        redis,
        settings,
        observer=observer,
        follower=cast_.follower,
        reader=cast_.rival,
        observation_id=observation_id,
        post_id=post.id,
    )
    await _assert_map(responses, session, anemone.id, observation_id)
    await _assert_contest(
        responses,
        slug=cast_.slug,
        observer=observer,
        rival=cast_.rival,
        observation_id=observation_id,
    )
    await _assert_badges_and_notifications(
        responses,
        observer=observer,
        follower=cast_.follower,
        observation_id=observation_id,
        anemone_id=anemone.id,
    )
    responses.assert_private(SPIL)
    await assert_no_raw_location_in_redis(redis, [SPIL_RAW])

    removed_after = await delete_and_wait(session, phase3_worker, observer, observation_id)
    record_testsuite_property("projections_removed_after_delete_seconds", round(removed_after, 3))
    assert removed_after <= PROJECTION_TARGET_SECONDS, (removed_after, phase3_worker.log())
    await _assert_deletion_removed_projections(
        responses,
        session,
        redis,
        settings,
        slug=cast_.slug,
        observer=observer,
        follower=cast_.follower,
        anemone_id=anemone.id,
        observation_id=observation_id,
    )
    responses.assert_private(SPIL)
    await assert_no_raw_location_in_redis(redis, [SPIL_RAW])
    assert_clean_worker_log(phase3_worker)


# --- Finalising the contest with a real worker ----------------------------------------------


async def _arrange_prize_contest(
    platform: Platform, responses: ResponseLog, observer: MobileUser, rival: MobileUser
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A prize-only badge (badge administration) and an active contest awarding it, joined
    by the observer and the rival. Returns the badge and the contest (admin views)."""
    moderator = await platform.register("moderator")
    await make_moderator(platform, moderator)
    prize = await responses.post(
        "/admin/badges",
        viewer=moderator,
        expected=201,
        json={
            "code": f"manisa_flora_{uuid.uuid4().hex[:8]}",
            "name_tr": "Manisa Flora Haftası Birincisi",
            "name_en": "Manisa Flora Week Winner",
            "tier": "special",
            "rule_type": "contest_prize",
        },
    )
    contest = await create_active_contest(
        platform,
        responses,
        moderator,
        slug=f"manisa-flora-{uuid.uuid4().hex[:8]}",
        ends_at=datetime.now(UTC) + timedelta(days=14),
        prize_badge_id=uuid.UUID(prize["id"]),
    )
    for participant in (observer, rival):
        await responses.post(f"/contests/{contest['slug']}/join", viewer=participant)
    return prize, contest


async def _finalise_and_wait(
    platform: Platform,
    worker: WorkerProcess,
    contest: dict[str, Any],
    observer: MobileUser,
) -> float:
    """The beat's lifecycle tick once the grace period after the end has passed; the
    seconds until the badges and notifications consumers delivered the results."""
    session, settings = platform.session, platform.settings
    ends_at = datetime.fromisoformat(contest["ends_at"])
    finalize_at = ends_at + timedelta(hours=settings.contests.finalize_grace_hours, minutes=1)
    report = await run_lifecycle(db.sessionmaker, settings=settings, now=finalize_at)
    assert (report.finished, report.finalized, report.failures) == (1, 1, 0)
    finalised = time.perf_counter()
    (finalized_event,) = await outbox_event_ids(
        session, aggregate_id=uuid.UUID(contest["id"]), event_type="contest.finalized"
    )

    async def results_delivered() -> bool:
        if not {"badges", "notifications"} <= await claimed_by(session, finalized_event):
            return False
        awards = await outbox_event_ids(
            session, aggregate_id=observer.user_id, event_type="badge.awarded"
        )
        # first_discovery and endemic_hunter, then the prize, contest_champion, contest_podium.
        return len(awards) == 5 and await all_claimed(session, awards, frozenset({"notifications"}))

    await wait_for_worker(results_delivered, worker, "the contest results")
    return time.perf_counter() - finalised


async def _assert_final_standings(
    responses: ResponseLog, slug: str, observer: MobileUser, rival: MobileUser
) -> None:
    detail = await responses.get(f"/contests/{slug}", viewer=observer)
    assert detail["status"] == "finished"
    assert detail["finalized_at"] is not None
    assert detail["me"] == {
        "joined": True,
        "score": 1.0,
        "entry_count": 1,
        "rank": 1,
        "is_winner": True,
    }
    board = await responses.get(f"/contests/{slug}/leaderboard", viewer=rival)
    assert board["finalized"] is True
    assert [(item["rank"], item["is_winner"]) for item in board["items"]] == [(1, True), (2, False)]
    assert board["me"] == {
        "joined": True,
        "score": 0.0,
        "entry_count": 0,
        "rank": 2,
        "is_winner": False,
    }


def contest_results(inbox: dict[str, Any]) -> list[dict[str, Any]]:
    return [item["payload"] for item in inbox["items"] if item["kind"] == "contest_result"]


@pytest.mark.slow
async def test_finalising_the_contest_as_the_beat_would_awards_the_prize_and_tells_everyone(
    platform: Platform,
    phase3_worker: WorkerProcess,
    redis: Redis,
    record_testsuite_property: Callable[[str, object], None],
) -> None:
    responses = ResponseLog(platform.client)
    observer = await platform.register("observer", display_name="Doğa Gözlemcisi")
    rival = await platform.register("rival")
    prize, contest = await _arrange_prize_contest(platform, responses, observer, rival)
    slug, contest_id = contest["slug"], contest["id"]
    observation_id = await submit_anemone(platform, observer, 737, phase3_worker)
    await wait_for_projections(
        platform.session,
        phase3_worker,
        observation_id=observation_id,
        observer_id=observer.user_id,
        badge_events=2,
    )

    delivered_after = await _finalise_and_wait(platform, phase3_worker, contest, observer)
    record_testsuite_property(
        "contest_results_after_finalisation_seconds", round(delivered_after, 3)
    )
    assert delivered_after <= PROJECTION_TARGET_SECONDS, (delivered_after, phase3_worker.log())

    await _assert_final_standings(responses, slug, observer, rival)
    mine = await responses.get("/badges/mine", viewer=observer)
    contest_awards = {
        award["badge"]["code"]: award["contest"] for award in mine["items"] if award["contest"]
    }
    assert set(contest_awards) == {prize["code"], "contest_champion", "contest_podium"}
    assert {brief["slug"] for brief in contest_awards.values()} == {slug}
    assert (await responses.get("/badges/mine", viewer=rival))["items"] == []

    winner_inbox = await responses.get("/notifications", viewer=observer)
    assert contest_results(winner_inbox) == [
        {"contest_id": contest_id, "slug": slug, "rank": 1, "score": 1.0, "is_winner": True}
    ]
    assert {
        item["payload"]["badge_code"]
        for item in winner_inbox["items"]
        if item["kind"] == "badge_awarded"
    } == {*EXPECTED_DISCOVERY_BADGES, prize["code"], "contest_champion", "contest_podium"}
    rival_inbox = await responses.get("/notifications", viewer=rival)
    assert contest_results(rival_inbox) == [
        {"contest_id": contest_id, "slug": slug, "rank": 2, "score": 0.0, "is_winner": False}
    ]
    responses.assert_private(SPIL)
    await assert_no_raw_location_in_redis(redis, [SPIL_RAW])
    assert_clean_worker_log(phase3_worker)


# --- The duplicate revocation flow, every worker in process ---------------------------------


@pytest.fixture
def workers(platform: Platform, test_broker_url: str) -> Iterator[InProcessWorkers]:
    """Every worker in process over the test vhost (its task queues emptied first)."""
    queues = ("verification", "default", "fanout", "badges")
    with purged_queues(test_broker_url, queues) as connection:
        yield InProcessWorkers(platform.settings, connection, platform.deps)


@dataclass(frozen=True, slots=True)
class RevocationCast:
    """The people of the revocation flow, their contest and their observations."""

    owner: MobileUser
    copier: MobileUser
    follower: MobileUser
    expert: MobileUser
    contest_slug: str
    original_id: uuid.UUID
    copy_id: uuid.UUID


async def _arrange_original_and_copy(
    platform: Platform, workers: InProcessWorkers, responses: ResponseLog
) -> tuple[RevocationCast, dict[uuid.UUID, dict[str, Any]]]:
    """The owner submits the original O, the copier the very same photo L; both joined a
    contest, a follower follows the copier. Returns the cast and the verify tasks."""
    session = platform.session
    owner = await platform.register("owner")
    copier = await platform.register("copier")
    follower = await platform.register("follower")
    expert = await platform.register("expert")
    await make_flower_expert(platform, expert)
    await follow(session, follower.user_id, copier.user_id)
    flora_week = await create_contest(
        session,
        slug=f"manisa-flora-{uuid.uuid4().hex[:8]}",
        starts_at=CONTEST_STARTS_AT,
        ends_at=datetime.now(UTC) + timedelta(days=14),
        region_wkt=MANISA_HABITAT_WKT,
        endemic_only=True,
        categories=["flower"],
    )
    for participant in (owner, copier):
        await responses.post(f"/contests/{flora_week.slug}/join", viewer=participant)
    photo = photo_at(747, SPIL)
    original_id = await platform.submit_photo(owner, photo, SPIL)
    copy_id = await platform.submit_photo(copier, photo, SPIL)
    assert await workers.relay() == 2
    verify_tasks = await workers.verify_tasks()
    assert set(verify_tasks) == {original_id, copy_id}
    cast_ = RevocationCast(owner, copier, follower, expert, flora_week.slug, original_id, copy_id)
    return cast_, verify_tasks


async def _assert_copy_projected(
    platform: Platform, responses: ResponseLog, redis: Redis, cast_: RevocationCast
) -> uuid.UUID:
    """Every consumer projected the verified copy L; returns L's post id."""
    session = platform.session
    copy_post = await share_post(session, cast_.copy_id)
    assert copy_post is not None
    store = timeline_store(platform.settings, redis)
    journal = await responses.get("/journal", viewer=cast_.copier)
    assert [item["observation_id"] for item in journal["items"]] == [str(cast_.copy_id)]
    feed = await responses.get("/feed", viewer=cast_.follower)
    assert item_of(feed, copy_post.id) is not None
    assert await redis.zscore(store.home(cast_.follower.user_id).key, str(copy_post.id))
    rows = await heatmap_rows(session, platform.anemone.id)
    assert [(row.resolution, row.observations) for row in rows] == [(4, 1), (5, 1), (6, 1)]
    entries = await responses.get(
        f"/contests/{cast_.contest_slug}/entries/mine", viewer=cast_.copier
    )
    assert [item["observation_id"] for item in entries["items"]] == [str(cast_.copy_id)]
    badges = await responses.get("/badges/mine", viewer=cast_.copier)
    assert {award["badge"]["code"] for award in badges["items"]} == EXPECTED_DISCOVERY_BADGES
    return copy_post.id


async def _approve_the_original(responses: ResponseLog, cast_: RevocationCast) -> None:
    """The flower expert: queue -> detail -> approve; the copy is revoked with it."""
    queue = await responses.get("/review/queue", viewer=cast_.expert)
    (waiting,) = queue["items"]
    assert waiting["observation_id"] == str(cast_.original_id)
    assert waiting["reasons"] == ["duplicate_conflict"]
    detail = await responses.get(f"/review/observations/{cast_.original_id}", viewer=cast_.expert)
    assert (str(cast_.copy_id), "verified") in {
        (item["observation_id"], item["observation_status"]) for item in detail["similar"]
    }
    decision = await responses.post(
        f"/review/observations/{cast_.original_id}/decision",
        viewer=cast_.expert,
        json={"action": "approve", "version_id": detail["version_id"]},
    )
    assert decision["status"] == "verified"
    assert decision["duplicate_copies"] == [
        {"observation_id": str(cast_.copy_id), "action": "revoked"}
    ]


async def _assert_copy_gone(
    platform: Platform,
    responses: ResponseLog,
    redis: Redis,
    cast_: RevocationCast,
    copy_post_id: uuid.UUID,
) -> None:
    """Every projection of L is gone and its photo is private; its badges persist."""
    session = platform.session
    copy = await load_observation(session, cast_.copy_id)
    assert copy.status is ObservationStatus.REJECTED
    assert copy.rejection_reason is RejectionReason.DUPLICATE
    assert copy.location_visibility is LocationVisibility.GENERALIZED
    assert (await responses.get("/journal", viewer=cast_.copier))["items"] == []
    post = await share_post(session, cast_.copy_id)
    assert post is not None
    assert post.deleted_at is not None
    store = timeline_store(platform.settings, redis)
    assert (await redis.hgetall(store.post_key(copy_post_id)))[b"deleted"] == b"1"
    assert await redis.zscore(store.home(cast_.follower.user_id).key, str(copy_post_id)) is None
    assert item_of(await responses.get("/feed", viewer=cast_.follower), copy_post_id) is None
    slug = cast_.contest_slug
    entries = await responses.get(f"/contests/{slug}/entries/mine", viewer=cast_.copier)
    assert entries["items"] == []
    standing = (await responses.get(f"/contests/{slug}", viewer=cast_.copier))["me"]
    assert (standing["score"], standing["entry_count"]) == (0.0, 0)
    notices = await responses.get("/notifications", viewer=cast_.copier)
    revoked_notice = {
        "observation_id": str(cast_.copy_id),
        "rejection_reason": "duplicate",
        "revoked": True,
    }
    assert revoked_notice in [
        item["payload"] for item in notices["items"] if item["kind"] == "observation_rejected"
    ]
    assert await derivative_buckets(session, copy.media_id) == only_in(Bucket.ORIGINALS)
    assert (await platform.view(None, cast_.copy_id)).status_code == 404
    badges = await responses.get("/badges/mine", viewer=cast_.copier)
    assert {award["badge"]["code"] for award in badges["items"]} == EXPECTED_DISCOVERY_BADGES


async def _assert_original_projected(
    platform: Platform, responses: ResponseLog, cast_: RevocationCast
) -> None:
    """O took L's place: one heatmap count (O's), O's journal and contest entries, badges."""
    rows = await heatmap_rows(platform.session, platform.anemone.id)
    assert [(row.resolution, row.observations) for row in rows] == [(4, 1), (5, 1), (6, 1)]
    journal = await responses.get("/journal", viewer=cast_.owner)
    (entry,) = journal["items"]
    assert (entry["observation_id"], entry["is_first_of_species"]) == (str(cast_.original_id), True)
    entries = await responses.get(
        f"/contests/{cast_.contest_slug}/entries/mine", viewer=cast_.owner
    )
    assert [(item["observation_id"], item["points"]) for item in entries["items"]] == [
        (str(cast_.original_id), 1.0)
    ]
    badges = await responses.get("/badges/mine", viewer=cast_.owner)
    assert {award["badge"]["code"] for award in badges["items"]} == EXPECTED_DISCOVERY_BADGES


async def test_approving_the_original_revokes_the_copy_and_every_projection_of_it(
    platform: Platform, workers: InProcessWorkers, redis: Redis
) -> None:
    responses = ResponseLog(platform.client)
    cast_, verify_tasks = await _arrange_original_and_copy(platform, workers, responses)

    # L is verified first (O's photo has no hashes yet) and every consumer projects it.
    assert await workers.verify(verify_tasks[cast_.copy_id]) is HandlingResult.VERIFIED
    delivered = await workers.settle()
    assert {(item.event_type, item.task_name) for item in delivered} >= {
        ("observation.verified", "circuif.default.agenda"),
        ("observation.verified", "circuif.fanout.feed"),
        ("badge.awarded", "circuif.default.notifications"),
    }
    copy_post_id = await _assert_copy_projected(platform, responses, redis, cast_)

    # O meets the accepted later copy: expert review with duplicate_conflict; approved.
    assert await workers.verify(verify_tasks[cast_.original_id]) is HandlingResult.EXPERT_REVIEW
    await workers.settle()
    await _approve_the_original(responses, cast_)

    # O's verification and L's revocation reach their consumers.
    delivered = await workers.settle()
    revoked_tasks = {
        item.task_name
        for item in delivered
        if item.event_type == "observation.verification_revoked"
        and item.aggregate_id == str(cast_.copy_id)
    }
    assert revoked_tasks == {
        "circuif.default.agenda",
        "circuif.default.notifications",
        "circuif.default.map",
        "circuif.fanout.feed",
        "circuif.default.contests",
    }
    (revoked_event,) = await outbox_event_ids(
        platform.session, aggregate_id=cast_.copy_id, event_type="observation.verification_revoked"
    )
    assert await claimed_by(platform.session, revoked_event) == REVOKED_CONSUMERS

    await _assert_copy_gone(platform, responses, redis, cast_, copy_post_id)
    await _assert_original_projected(platform, responses, cast_)
    responses.assert_private(SPIL)
    await assert_no_raw_location_in_redis(redis, [SPIL_RAW])
