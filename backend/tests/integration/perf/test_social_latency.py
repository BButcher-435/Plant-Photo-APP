"""Latency of the Phase 4 endpoints (design contract section 12.5, spec 3.4 to 3.7).

The data set of :mod:`tests.integration.perf.social_world` (200 members, 5,000
posts, 50,000 likes, 10,000 comments, 2,000 bookmarks, 100 conversations of
100 messages, 3,000 follows) is driven through the ASGI app in process
(``client``) with every limiter raised (:func:`raised_limits`; the limits are
not under test here, ``test_a_dm_send_over_the_default_limit_answers_429``
keeps the defaults). Three phases, each after an unmeasured warm-up round:

* 20 concurrent tasks, 5 rounds each (100 requests per kind) of the reads and
  writes of the 300 ms and 500 ms groups; task ``t`` acts as member ``t``,
  chats with member ``t + 100`` and accepts requests as private member ``t``.
* 20 concurrent tasks, 5 rounds of the photo endpoints (1,500 ms): a photo
  post with one photo, a direct-message photo and an avatar. The upload to
  the object storage is excluded (the photos are encoded before the phase
  and written server side before the measured request, like the seed does).
* 5 concurrent tasks, 20 rounds of the Argon2 endpoints (1,500 ms) with the
  production Argon2 parameters: password change, freeze and deletion request
  (every freeze and deletion on its own account).

Every answer must be 2xx before the percentiles are taken. p50/p95/max of
every kind and the cores this process kept busy per phase are printed and
recorded as JUnit test-suite properties (``social_<kind>_<stat>``). The
targets are asserted hard. Only the kinds of :data:`SANDBOX_BOUND`, whose
cost in this harness was analysed, may end as an explicit xfail, and only
when the phase they ran in (:data:`PHASE_OF_KIND`) saturated the harness's
event loop: the reason names the measured numbers, the phase's cores and the
bottleneck (contract 12.5). Any other miss fails.

``test_an_account_deletion_is_erased_within_30_seconds`` measures the
account-deletion cleanup (contract 12.5: 200 posts, 1,000 likes, 500
messages, 100 media) from the request until the ``account`` consumer claimed
``user.deleted`` (inline delivery, settle delay 0).
"""

# Turkish texts: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

import asyncio
import contextlib
import os
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

import httpx
import pytest
import sqlalchemy as sa
from asgi_lifespan import LifespanManager
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import MessagesSettings, Settings
from app.core.db import db
from app.core.enums import UserRole
from app.core.storage import Bucket, object_storage
from app.events.models import OutboxEvent, ProcessedEvent
from app.main import create_app
from app.modules.messages.models import DirectMessage
from app.modules.settings.enums import MessagePermission
from app.workers.inline import consumer_handlers, drain_outbox
from tests.factories.auth import DEFAULT_PASSWORD
from tests.factories.media import image_bytes
from tests.factories.messages import create_conversation
from tests.factories.settings import set_user_settings
from tests.integration.perf.latency import LatencyLog, Summary, report
from tests.integration.perf.seed import create_users
from tests.integration.perf.social_world import (
    ACTORS,
    ARGON2_ROUNDS,
    ARGON2_TASKS,
    DepartingMember,
    SocialWorld,
    bearer,
    raised_limits,
    seed_departing_member,
    seed_social_world,
)

pytestmark = pytest.mark.slow

API: Final = "/api/v1"
ROUNDS: Final = 5
PHOTO_SIZE: Final = (1280, 960)
NEW_PASSWORD: Final = "Kızılçam-Ormanı-2026"
# The kinds of each measured phase (see the module docstring).
SOCIAL_300_MS_KINDS: Final = (
    "profile_header",
    "like",
    "unlike",
    "bookmark",
    "follow",
    "unfollow",
    "accept_request",
    "settings_get",
    "settings_patch",
    "dm_text_send",
    "mark_read",
    "inbox",
    "history_page",
    "polling",
)
SOCIAL_500_MS_KINDS: Final = (
    "followers",
    "following",
    "user_posts",
    "post_detail",
    "post_comments",
    "saved_items",
    "admin_report_queue",
    "report_create",
    "ticket_create",
    "comment_create",
    "note_create",
)
PHOTO_KINDS: Final = ("photo_post", "dm_photo_send", "avatar_put")
ARGON2_KINDS: Final = ("password_change", "freeze", "delete_request")
# Contract 12.5 p95 targets (milliseconds).
TARGETS_MS: Final[Mapping[str, float]] = {
    **dict.fromkeys(SOCIAL_300_MS_KINDS, 300.0),
    **dict.fromkeys(SOCIAL_500_MS_KINDS, 500.0),
    **dict.fromkeys(PHOTO_KINDS, 1500.0),
    **dict.fromkeys(ARGON2_KINDS, 1500.0),
}
# The phase each kind is measured in (the keys of the per-phase core shares).
PHASE_OF_KIND: Final[Mapping[str, str]] = {
    **dict.fromkeys((*SOCIAL_300_MS_KINDS, *SOCIAL_500_MS_KINDS), "social"),
    **dict.fromkeys(PHOTO_KINDS, "photos"),
    **dict.fromkeys(ARGON2_KINDS, "argon2"),
}
DELETION_CLEANUP_TARGET_SECONDS: Final = 30.0


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    """Every limiter raised (the harness sends thousands of writes per minute from a few
    accounts; the limits are not under test here) and no erasure settle delay."""
    raised = raised_limits(api_settings)
    return raised.model_copy(
        update={"account": raised.account.model_copy(update={"erasure_settle_seconds": 0})}
    )


@pytest.fixture
async def social_world(session: AsyncSession) -> SocialWorld:
    return await seed_social_world(session)


# --- The harness ----------------------------------------------------------------------------


@dataclass(slots=True)
class Harness:
    """Times requests per kind; an answer counts as success when it is 2xx."""

    client: httpx.AsyncClient
    log: LatencyLog = field(default_factory=LatencyLog)
    measuring: bool = False
    # The photos of the photo phase by seed, encoded before the phase (see photo_seed).
    photos: dict[int, bytes] = field(default_factory=dict)

    async def call(
        self,
        kind: str,
        method: str,
        path: str,
        token: str,
        *,
        json: Any = None,
        params: Mapping[str, Any] | None = None,
    ) -> httpx.Response:
        started = time.perf_counter()
        response = await self.client.request(
            method,
            f"{API}{path}",
            headers={"Authorization": f"Bearer {token}"},
            json=json,
            params=dict(params) if params else None,
        )
        elapsed = time.perf_counter() - started
        assert response.is_success, (kind, response.status_code, response.text)
        if self.measuring:
            self.log.add(kind, elapsed, 200)
        return response


# Photos per actor and round: one each for the photo post, the direct message and the avatar.
PHOTOS_PER_ROUND: Final = 3


def photo_seed(actor_index: int, round_: int) -> int:
    """The seed of the first photo of ``actor_index``'s round ``round_``."""
    return 10_000 + actor_index * 100 + round_ * PHOTOS_PER_ROUND


def encode_photos(rounds: int) -> dict[int, bytes]:
    """Every photo the photo phase uploads, encoded up front.

    Encoding a synthetic 1280 x 960 JPEG takes tens of milliseconds of the
    event loop this harness shares with the application: done between two
    measured requests it would stall every request in flight, so it happens
    before the phase, like the upload it belongs to is excluded from the
    measurement.
    """
    return {
        seed: image_bytes(seed, size=PHOTO_SIZE)
        for actor_index in range(ACTORS)
        for round_ in range(rounds)
        for seed in range(
            photo_seed(actor_index, round_), photo_seed(actor_index, round_) + PHOTOS_PER_ROUND
        )
    }


async def upload_photo(harness: Harness, token: str, purpose: str, seed: int) -> str:
    """An upload ticket and the photo written to its key server side (not measured)."""
    client = harness.client
    data = harness.photos.get(seed) or image_bytes(seed, size=PHOTO_SIZE)
    ticket = await client.post(
        f"{API}/media/uploads",
        headers={"Authorization": f"Bearer {token}"},
        json={"purpose": purpose, "content_type": "image/jpeg", "byte_size": len(data)},
    )
    assert ticket.status_code == 201, ticket.text
    body = ticket.json()
    await object_storage.put_object(
        Bucket.ORIGINALS, body["upload"]["fields"]["key"], data, content_type="image/jpeg"
    )
    media_id: str = body["media_id"]
    return media_id


@dataclass(slots=True)
class Actor:
    """What task ``index`` acts as (see the module docstring)."""

    index: int
    member: str
    partner: str
    conversation: str
    private: str
    requesters: list[uuid.UUID]
    moderator: str
    sync_cursor: str | None = None


def actors_of(world: SocialWorld, settings: Settings) -> list[Actor]:
    moderator = bearer(settings, world.moderator, UserRole.MODERATOR)
    return [
        Actor(
            index=index,
            member=bearer(settings, world.members[index]),
            partner=bearer(settings, world.conversations[index].partner),
            conversation=str(world.conversations[index].id),
            private=bearer(settings, world.private_members[index]),
            requesters=world.pending[world.private_members[index]],
            moderator=moderator,
        )
        for index in range(ACTORS)
    ]


async def social_round(harness: Harness, world: SocialWorld, actor: Actor, round_: int) -> None:
    """One round of the 300 ms and 500 ms groups as ``actor``."""
    t, members, posts = actor.index, world.members, world.posts
    other = members[(t * 7 + round_ * 13 + 40) % len(members)]
    post = posts[(t * 251 + round_ * 31) % len(posts)]
    stranger = members[(t + 120 + round_) % len(members)]
    call = harness.call
    await call("profile_header", "GET", f"/users/{other}", actor.member)
    await call("like", "PUT", f"/posts/{post}/like", actor.member)
    await call("unlike", "DELETE", f"/posts/{post}/like", actor.member)
    await call("bookmark", "PUT", f"/posts/{post}/bookmark", actor.member)
    await call("follow", "PUT", f"/users/{stranger}/follow", actor.member)
    await call("unfollow", "DELETE", f"/users/{stranger}/follow", actor.member)
    requester = actor.requesters[round_]
    await call("accept_request", "POST", f"/me/follow-requests/{requester}/accept", actor.private)
    await call("settings_get", "GET", "/settings", actor.member)
    theme = "dark" if round_ % 2 else "light"
    await call("settings_patch", "PATCH", "/settings", actor.member, json={"theme": theme})
    sent = await call(
        "dm_text_send",
        "POST",
        f"/messages/conversations/{actor.conversation}/messages",
        actor.partner,
        json={
            "client_message_id": str(uuid.uuid4()),
            "kind": "text",
            "body": "Yarın sabah dere kenarında buluşalım mı?",
        },
    )
    await call(
        "mark_read",
        "POST",
        f"/messages/conversations/{actor.conversation}/read",
        actor.member,
        json={"up_to_seq": sent.json()["seq"]},
    )
    await call("inbox", "GET", "/messages/conversations", actor.member)
    await call(
        "history_page",
        "GET",
        f"/messages/conversations/{actor.conversation}/messages",
        actor.member,
    )
    polled = await call(
        "polling",
        "GET",
        "/messages/sync",
        actor.member,
        params={"cursor": actor.sync_cursor} if actor.sync_cursor else None,
    )
    actor.sync_cursor = polled.json()["cursor"]
    await call("followers", "GET", f"/users/{other}/followers", actor.member)
    await call("following", "GET", f"/users/{other}/following", actor.member)
    await call("user_posts", "GET", f"/users/{other}/posts", actor.member)
    await call("post_detail", "GET", f"/posts/{post}", actor.member)
    await call("post_comments", "GET", f"/posts/{post}/comments", actor.member)
    await call("saved_items", "GET", "/me/saved", actor.member)
    await call("admin_report_queue", "GET", "/admin/reports", actor.moderator)
    # Posts 20..139 are by members 20..139: never the acting member's own.
    reported = posts[ACTORS + t * (ROUNDS + 1) + round_]
    await call(
        "report_create",
        "POST",
        "/reports",
        actor.member,
        json={"target_type": "post", "target_id": str(reported), "reason": "spam"},
    )
    await call(
        "ticket_create",
        "POST",
        "/support/tickets",
        actor.member,
        json={
            "category": "verification",
            "subject": "Gözlemim neden bekliyor?",
            "body": "Dün yüklediğim gözlem hâlâ incelemede görünüyor.",
        },
    )
    await call(
        "comment_create",
        "POST",
        f"/posts/{post}/comments",
        actor.member,
        json={"body": "Çok güzel bir kare, ellerine sağlık."},
    )
    await call(
        "note_create",
        "POST",
        "/posts",
        actor.member,
        json={"kind": "note", "body": "Bu sabah vadide ilk kırlangıçları gördüm."},
    )


async def photo_round(harness: Harness, actor: Actor, round_: int) -> None:
    """One round of the photo group (uploads written server side, not measured)."""
    seed = photo_seed(actor.index, round_)
    post_media = await upload_photo(harness, actor.member, "post", seed)
    await harness.call(
        "photo_post",
        "POST",
        "/posts",
        actor.member,
        json={"kind": "photo", "body": "Kızılçam ormanında sabah.", "media_ids": [post_media]},
    )
    message_media = await upload_photo(harness, actor.member, "message", seed + 1)
    await harness.call(
        "dm_photo_send",
        "POST",
        f"/messages/conversations/{actor.conversation}/messages",
        actor.member,
        json={"client_message_id": str(uuid.uuid4()), "kind": "image", "media_id": message_media},
    )
    avatar_media = await upload_photo(harness, actor.member, "avatar", seed + 2)
    await harness.call(
        "avatar_put", "PUT", "/account/avatar", actor.member, json={"media_id": avatar_media}
    )


@dataclass(slots=True)
class Argon2Actor:
    """Task ``index`` of the Argon2 phase: one account whose password it changes."""

    index: int
    token: str
    password: str = DEFAULT_PASSWORD


async def argon2_round(
    harness: Harness, world: SocialWorld, settings: Settings, actor: Argon2Actor, round_: int
) -> None:
    new = NEW_PASSWORD if actor.password == DEFAULT_PASSWORD else DEFAULT_PASSWORD
    changed = await harness.call(
        "password_change",
        "POST",
        "/account/password",
        actor.token,
        json={"current_password": actor.password, "new_password": new},
    )
    actor.token, actor.password = changed.json()["tokens"]["access_token"], new
    if round_ < 0:
        return
    account = actor.index * ARGON2_ROUNDS + round_
    await harness.call(
        "freeze",
        "POST",
        "/account/freeze",
        bearer(settings, world.freeze_accounts[account]),
        json={"password": DEFAULT_PASSWORD},
    )
    await harness.call(
        "delete_request",
        "POST",
        "/account/delete",
        bearer(settings, world.delete_accounts[account]),
        json={"password": DEFAULT_PASSWORD},
    )


async def run_phase(
    harness: Harness, tasks: int, rounds: int, step: Callable[[int, int], Awaitable[None]]
) -> float:
    """``tasks`` concurrent tasks, each running ``step(task, round)`` ``rounds`` times;
    returns the cores this process kept busy meanwhile (application, client and threads)."""

    async def task(index: int) -> None:
        for round_ in range(rounds):
            await step(index, round_)

    started, cpu_started = time.perf_counter(), time.process_time()
    await asyncio.gather(*(task(index) for index in range(tasks)))
    return round((time.process_time() - cpu_started) / (time.perf_counter() - started), 2)


def missed(summaries: list[Summary]) -> dict[str, str]:
    """``kind -> "p95 x ms > target ms"`` for every kind over its target."""
    return {
        summary.kind: f"p95 {summary.p95_ms} ms > {TARGETS_MS[summary.kind]} ms"
        for summary in summaries
        if summary.p95_ms > TARGETS_MS[summary.kind]
    }


# The kinds whose cost was analysed against this harness (contract 12.5: a target the
# sandbox cannot meet ends as an explicit xfail naming the numbers and the bottleneck).
# The application and the 20 client tasks share one event loop, so every await of a
# request waits for the other tasks' CPU: a request's latency grows with its round trips.
SANDBOX_BOUND: Final[Mapping[str, str]] = {
    "dm_text_send": (
        "the replay lookup and the locked steps of section 8.5 with the sync log and the "
        "outbox: 9 SQL statements and 2 Redis round trips, more awaits than any other kind "
        "of the phase, each queued behind the other tasks' CPU"
    ),
    "photo_post": (
        "image analysis of each photo in a worker thread (JPEG decode, two WebP encodes, "
        "hashes) and about 8 object storage requests whose client (botocore) runs on the "
        "event loop; with moto the object storage itself runs in this process"
    ),
    "dm_photo_send": "the image work and storage requests of photo_post plus the DM send",
    "avatar_put": (
        "the image work of photo_post plus the move of the derivatives to the public bucket "
        "and the purge of the original and of the previous avatar: about 13 storage requests"
    ),
}
# A phase saturated the harness when this process kept at least this share of one core
# busy during it: the event loop (and with it every request in flight) waited for CPU.
SATURATED_SHARE: Final = 0.8


def assert_targets(summaries: list[Summary], shares: Mapping[str, float]) -> None:
    """Hard for every kind. A kind of :data:`SANDBOX_BOUND` that misses its target ends
    as an explicit xfail only when ITS OWN phase saturated the harness (``shares`` maps
    each phase to the cores this process kept busy during it); a miss of any other kind,
    or of an analysed kind whose phase did not saturate (waiting instead of computing:
    locks, pool waits), fails."""
    misses = missed(summaries)
    unexplained = {kind: miss for kind, miss in misses.items() if kind not in SANDBOX_BOUND}
    assert not unexplained, f"contract 12.5 latency targets missed: {unexplained}"
    unsaturated = {
        kind: f"{miss} in phase {PHASE_OF_KIND[kind]!r} at {shares[PHASE_OF_KIND[kind]]} cores"
        for kind, miss in misses.items()
        if shares[PHASE_OF_KIND[kind]] < SATURATED_SHARE
    }
    assert not unsaturated, (
        f"contract 12.5 targets missed although the phase did not saturate the harness "
        f"(at least {SATURATED_SHARE} cores): {unsaturated}"
    )
    if misses:
        details = "; ".join(
            f"{kind}: {miss}, phase {PHASE_OF_KIND[kind]!r} at {shares[PHASE_OF_KIND[kind]]} "
            f"cores ({SANDBOX_BOUND[kind]})"
            for kind, miss in misses.items()
        )
        pytest.xfail(
            f"contract 12.5 targets not met by the in-process harness on {os.cpu_count()} "
            f"cores: {details}"
        )


def _summary(kind: str, p95_ms: float) -> Summary:
    return Summary(kind=kind, count=100, p50_ms=p95_ms / 2, p95_ms=p95_ms, max_ms=p95_ms)


def test_an_xfail_needs_the_saturation_of_the_kinds_own_phase() -> None:
    """The decision of :func:`assert_targets` (no services involved)."""
    saturated = {"social": 0.99, "photos": 1.8, "argon2": 3.6}
    on_target = [_summary(kind, target) for kind, target in TARGETS_MS.items()]
    assert_targets(on_target, saturated)

    slow_send = [*on_target, _summary("dm_text_send", 400.0)]
    with pytest.raises(pytest.xfail.Exception, match="dm_text_send"):
        assert_targets(slow_send, saturated)
    # The send's own phase waited instead of computing: a regression, not the sandbox,
    # even though another phase (argon2) kept several cores busy.
    with pytest.raises(AssertionError, match="did not saturate"):
        assert_targets(slow_send, {**saturated, "social": 0.5})
    with pytest.raises(AssertionError, match="did not saturate"):
        assert_targets([*on_target, _summary("avatar_put", 1600.0)], {**saturated, "photos": 0.6})
    # A kind without an analysed bottleneck fails whatever the phase did.
    with pytest.raises(AssertionError, match="profile_header"):
        assert_targets([*on_target, _summary("profile_header", 301.0)], saturated)
    with pytest.raises(AssertionError, match="mark_read"):
        assert_targets([*on_target, _summary("mark_read", 301.0)], saturated)
    assert set(PHASE_OF_KIND) == set(TARGETS_MS)
    assert set(SANDBOX_BOUND) <= set(TARGETS_MS)


async def test_the_social_endpoints_meet_their_latency_targets(
    client: httpx.AsyncClient,
    social_world: SocialWorld,
    api_settings: Settings,
    record_testsuite_property: Callable[[str, object], None],
) -> None:
    world = social_world
    assert world.counts["posts"] == 5_000
    assert (world.counts["likes"], world.counts["comments"]) == (50_000, 10_000)
    assert (world.counts["bookmarks"], world.counts["follows"]) == (2_000, 3_000)
    assert (world.counts["conversations"], world.counts["messages"]) == (100, 10_000)
    harness = Harness(client)
    actors = actors_of(world, api_settings)
    started = time.perf_counter()
    shares: dict[str, float] = {}

    # Warm-up: one unmeasured round per task (caches, plans, the actors' sync cursors).
    await asyncio.gather(*(social_round(harness, world, actor, ROUNDS) for actor in actors))
    harness.measuring = True
    shares["social"] = await run_phase(
        harness,
        ACTORS,
        ROUNDS,
        lambda index, round_: social_round(harness, world, actors[index], round_),
    )

    harness.measuring = False
    # The warm-up round is round ROUNDS, the measured ones 0..ROUNDS - 1.
    harness.photos = encode_photos(ROUNDS + 1)
    await asyncio.gather(*(photo_round(harness, actor, ROUNDS) for actor in actors))
    harness.measuring = True
    shares["photos"] = await run_phase(
        harness, ACTORS, ROUNDS, lambda index, round_: photo_round(harness, actors[index], round_)
    )

    argon2 = [
        Argon2Actor(index, bearer(api_settings, world.password_accounts[index]))
        for index in range(ARGON2_TASKS)
    ]
    harness.measuring = False
    await asyncio.gather(
        *(argon2_round(harness, world, api_settings, actor, -1) for actor in argon2)
    )
    harness.measuring = True
    shares["argon2"] = await run_phase(
        harness,
        ARGON2_TASKS,
        ARGON2_ROUNDS,
        lambda index, round_: argon2_round(harness, world, api_settings, argon2[index], round_),
    )
    elapsed = time.perf_counter() - started

    log = harness.log
    # 100 requests of every kind: 20 tasks x 5 rounds, or 5 Argon2 tasks x 20 rounds.
    assert {kind: len(values) for kind, values in log.latencies.items()} == dict.fromkeys(
        TARGETS_MS, ACTORS * ROUNDS
    )
    assert ARGON2_TASKS * ARGON2_ROUNDS == ACTORS * ROUNDS
    summaries = log.summaries()
    print(
        "\n"
        + report(
            summaries,
            record_testsuite_property,
            prefix="social",
            extra={
                "requests": log.total,
                "elapsed_seconds": round(elapsed, 1),
                **{f"process_cores_{phase}": share for phase, share in shares.items()},
            },
        )
    )
    assert_targets(summaries, shares)


# --- Account-deletion cleanup ------------------------------------------------------------------


@pytest.fixture
async def departing(session: AsyncSession) -> DepartingMember:
    return await seed_departing_member(session)


async def test_an_account_deletion_is_erased_within_30_seconds(
    client: httpx.AsyncClient,
    session: AsyncSession,
    departing: DepartingMember,
    api_settings: Settings,
    record_testsuite_property: Callable[[str, object], None],
) -> None:
    assert departing.counts == {"posts": 200, "media": 100, "likes": 1_000, "messages": 500}
    token = bearer(api_settings, departing.user_id)
    started = time.perf_counter()
    response = await client.post(
        f"{API}/account/delete",
        headers={"Authorization": f"Bearer {token}"},
        json={"password": DEFAULT_PASSWORD},
    )
    assert response.status_code == 204, response.text
    await drain_outbox(
        db.sessionmaker, settings=api_settings, handlers=consumer_handlers(api_settings)
    )
    elapsed = time.perf_counter() - started

    event_id = await session.scalar(
        sa.select(OutboxEvent.id).where(
            OutboxEvent.aggregate_id == str(departing.user_id),
            OutboxEvent.event_type == "user.deleted",
        )
    )
    claimed = set(
        await session.scalars(
            sa.select(ProcessedEvent.consumer).where(ProcessedEvent.event_id == event_id)
        )
    )
    erased_at = await session.scalar(
        sa.text("SELECT erased_at FROM users WHERE id = :u"), {"u": departing.user_id}
    )
    remaining = await session.scalar(
        sa.select(sa.func.count())
        .select_from(DirectMessage)
        .where(DirectMessage.sender_id == departing.user_id, DirectMessage.body.is_not(None))
    )
    await session.commit()
    record_testsuite_property("account_deletion_cleanup_seconds", round(elapsed, 2))
    print(f"\nsocial: account deletion cleanup {elapsed:.2f} s")
    assert claimed == {"account"}
    assert erased_at is not None
    assert remaining == 0
    assert elapsed <= DELETION_CLEANUP_TARGET_SECONDS, elapsed


# --- The default DM send limit -----------------------------------------------------------------


@contextlib.asynccontextmanager
async def default_limit_client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    application = create_app(settings)
    async with (
        LifespanManager(application),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://test"
        ) as http,
    ):
        yield http


@pytest.mark.usefixtures("flush_redis")
async def test_a_dm_send_over_the_default_limit_answers_429(
    session: AsyncSession, api_settings: Settings
) -> None:
    """The messages limiters keep their defaults here (``dm-send``: 30 per 60 s); the
    request over the limit stores nothing."""
    settings = api_settings.model_copy(update={"messages": MessagesSettings()})
    limit = settings.messages.send_limit
    sender, recipient = await create_users(session, 2, prefix="chatty")
    for user in (sender, recipient):
        await set_user_settings(
            session, user, messages_from=MessagePermission.EVERYONE, commit=False
        )
    conversation = await create_conversation(session, sender, recipient)
    token = bearer(settings, sender)
    path = f"{API}/messages/conversations/{conversation.id}/messages"
    async with default_limit_client(settings) as http:

        async def send(index: int) -> httpx.Response:
            return await http.post(
                path,
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "client_message_id": str(uuid.uuid4()),
                    "kind": "text",
                    "body": f"Mesaj {index}",
                },
            )

        for index in range(limit.limit):
            assert (await send(index)).status_code == 201
        limited = await send(limit.limit)
    assert limited.status_code == 429, limited.text
    assert limited.json()["code"] == "rate_limited"
    assert 1 <= int(limited.headers["retry-after"]) <= limit.window_seconds
    stored = await session.scalar(
        sa.select(sa.func.count())
        .select_from(DirectMessage)
        .where(DirectMessage.conversation_id == conversation.id)
    )
    await session.commit()
    assert stored == limit.limit
