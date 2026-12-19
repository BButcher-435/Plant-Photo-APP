"""Phase 4 end to end: the social network, direct messages, moderation and the account.

Design contract (Phase 4) sections 12.4, 15.13 and 16.7, spec sections 3.4 to
3.7. Real processes (:mod:`tests.integration.e2e.phase4`): two API servers
(P1, P2) and one Celery worker on every queue (no beat, relay kicks on), the
session's object storage. A (Ayşe) uses P1 over HTTP and WebSocket, B
(Mehmet) P2, the moderator M and the tree expert E P1, anonymous visitors
P2. Species and the contest come from factories.

1. A goes private (location precision generalized, messages from followers);
   B and anonymous visitors get 404 for A's posts, journal and badges.
2. B's follow is a pending request; A accepts it (``follow_request`` with
   actor B, ``follow_accepted`` with actor A, counters 1/1), then A goes
   public.
3. A's Kızılçam (EXIF GPS ``P_OBS``) is verified; A's followers-only photo
   post (EXIF GPS ``P_POST``) and the share post reach B's home with the
   res-7 cell centre and EXIF-free presigned photos whose originals are gone;
   anonymous explore shows the share post only; A captions it. A second
   Kızılçam whose photo was taken about 200 km away goes to expert review
   with ``exif_location_mismatch`` and a rounded distance (contract 16.7).
4. Likes, comments, replies and bookmarks: exact counters, one notification
   each, B's saved items newest first.
5. Sockets on P1 and P2: B opens the conversation (consent), A's card and
   photo reach B's socket within 2 s; the photo is B's only; a message sent
   while B's socket is closed is polled with the last cursor; B's read
   receipt reaches A's socket; B's ``message_received`` is read.
6. B's abusive message and note are reported, A blocks B (follows and
   counters gone, feeds and profiles separated, no more messages), M removes
   the message, hides and restores the note; a note with a map link is held
   with a system report.
7. A freezes: tokens and socket end, explore drops A's post until A
   reactivates.
8. A deletes the account: every effect of contract 9.10 within 10 s, the
   e-mail and username can be registered again.
9. ``projection_seconds`` <= 10 and ``ws_delivery_seconds_p95`` <= 2 are
   asserted and recorded as JUnit test-suite properties; the scenario stays
   within its 120 s budget.
10. Privacy: no body or frame reveals a raw point, altitude, EXIF, original
    object key, another user's e-mail or a password/refresh-token hash;
    Redis holds no raw location after steps 5, 6 and 8, and nothing of A's
    former identity after step 8.
"""

# Turkish texts and names: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001, RUF002

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit, urlunsplit

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli import EXIT_OK, change_specialty, grant_role
from app.core.config import Settings
from app.core.db import db
from app.core.enums import UserRole
from app.modules.auth.service import AUTH_STATE_TOMBSTONE, AuthStateCache
from app.modules.feed.timeline import TimelineStore
from app.modules.media.service import purge_discarded_media
from app.modules.observations.verification.builtin_rules import REASON_EXIF_LOCATION_MISMATCH
from app.modules.species.service import SpeciesBrief
from tests.factories.auth import unique_email, unique_username
from tests.factories.contests import create_contest
from tests.factories.media import image_bytes
from tests.factories.observations import submission_body
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.conftest import S3Backend, UploadToPresigned
from tests.integration.e2e.helpers import (
    RawPoint,
    assert_metadata_free_webp,
    fetch,
    is_presigned_private_url,
)
from tests.integration.e2e.phase3 import VERIFIED_CONSUMERS, heatmap_rows
from tests.integration.e2e.phase4 import (
    MANISA_WKT,
    MAP_LINK_NOTE,
    P_FAR,
    P_OBS,
    P_POST,
    P_REVIEW,
    PINE_HABITAT_WKT,
    PROJECTION_TARGET_SECONDS,
    RAW_POINTS,
    SCENARIO_BUDGET_SECONDS,
    SOCKET_CLOSE_TARGET_SECONDS,
    WS_DELIVERY_TARGET_SECONDS,
    Actor,
    MediaObjects,
    Recorder,
    Socket,
    Stack,
    Timings,
    bbox_around,
    claimed_by,
    count_rows,
    event_ids,
    generalized_location,
    login,
    media_objects,
    media_state,
    redis_texts,
    register,
    remaining_rows,
    running_stack,
    scalar,
    stored_buckets,
)
from tests.privacy import assert_no_raw_location_in_redis, assert_no_text_in_redis

pytestmark = pytest.mark.slow

PINE_GBIF_KEY: Final = 5285637
THUMB_SIDE: Final = 256
DISPLAY_SIDE: Final = 1280
ABUSIVE_TEXT: Final = "Seni her yerde bulurum."
REDIS_POINTS: Final = [(point.latitude, point.longitude, point.altitude_m) for point in RAW_POINTS]


# --- Fixtures ---------------------------------------------------------------------------------


@pytest.fixture
async def redis(api_settings: Settings) -> AsyncIterator[Redis]:
    client = Redis.from_url(api_settings.redis.url)
    try:
        yield client
    finally:
        await client.aclose()


@pytest.fixture
def stack(
    worker_resources: Settings,
    clean_database: None,
    test_broker_url: str,
    tmp_path: Path,
) -> Iterator[Stack]:
    """Both API processes and the worker; they stop before the tables are truncated."""
    with running_stack(worker_resources, test_broker_url, tmp_path) as running:
        yield running


@pytest.fixture
async def pine(session: AsyncSession) -> SpeciesBrief:
    """Kızılçam (*Pinus brutia*): a common tree of western Anatolia, not location sensitive."""
    return await create_species(
        session,
        scientific_name="Pinus brutia",
        common_name_tr="Kızılçam",
        common_name_en="Turkish pine",
        category_code="tree",
        habitat_wkt=PINE_HABITAT_WKT,
        external_refs={"gbif_key": PINE_GBIF_KEY},
        rarity_score=0.05,
    )


# --- The scenario state -----------------------------------------------------------------------


@dataclass(slots=True)
class Scenario:
    """Everything the steps share: the platform, the people and what they created."""

    stack: Stack
    recorder: Recorder
    timings: Timings
    session: AsyncSession
    redis: Redis
    settings: Settings
    s3: S3Backend
    upload_to_presigned: UploadToPresigned
    pine: SpeciesBrief
    anemone: SpeciesBrief
    contest_slug: str
    p1: httpx.AsyncClient
    p2: httpx.AsyncClient
    actors: dict[str, Actor] = field(default_factory=dict)
    ids: dict[str, str] = field(default_factory=dict)
    media: dict[str, MediaObjects] = field(default_factory=dict)
    sockets: dict[str, Socket] = field(default_factory=dict)

    @property
    def a(self) -> Actor:
        return self.actors["a"]

    @property
    def b(self) -> Actor:
        return self.actors["b"]

    @property
    def m(self) -> Actor:
        return self.actors["m"]

    @property
    def e(self) -> Actor:
        return self.actors["e"]

    async def upload(self, actor: Actor, purpose: str, data: bytes) -> str:
        """Request an upload and POST the photo to its presigned form; the media id.

        The upload form names the caller's own upload key by design (the Phase 2 upload
        protocol), so the kept copy of the ticket leaves the form out of the sweep.
        """
        response = await actor.http.post(
            "/api/v1/media/uploads",
            headers=actor.headers,
            json={"purpose": purpose, "content_type": "image/jpeg", "byte_size": len(data)},
        )
        assert response.status_code == 201, response.text
        ticket = response.json()
        self.recorder.keep(
            "POST /media/uploads -> 201",
            actor,
            {key: value for key, value in ticket.items() if key != "upload"},
        )
        await self.upload_to_presigned(ticket["upload"], data, "image/jpeg")
        media_id: str = ticket["media_id"]
        return media_id

    async def send(self, sender: Actor, expected: int = 201, **message: Any) -> Any:
        """Send a direct message in the scenario's conversation."""
        return await self.recorder.post(
            f"/messages/conversations/{self.ids['conversation']}/messages",
            viewer=sender,
            expected=expected,
            json_body={"client_message_id": str(uuid.uuid4()), **message},
        )

    async def explore_ids(self) -> set[str]:
        page = await self.recorder.get("/feed/explore", viewer=None)
        return {item["post"]["id"] for item in page["items"]}

    async def home(self, viewer: Actor) -> list[dict[str, Any]]:
        page = await self.recorder.get("/feed", viewer=viewer)
        items: list[dict[str, Any]] = page["items"]
        return items

    async def inbox(self, viewer: Actor) -> list[dict[str, Any]]:
        page = await self.recorder.get("/notifications", viewer=viewer)
        items: list[dict[str, Any]] = page["items"]
        return items


def public_user(actor: Actor) -> dict[str, Any]:
    return {
        "id": str(actor.user_id),
        "username": actor.username,
        "display_name": actor.display_name,
        "avatar_url": None,
    }


def photo(seed: int, point: RawPoint) -> bytes:
    """A distinct JPEG whose EXIF GPS block holds ``point``."""
    return image_bytes(seed, gps=(point.latitude, point.longitude, point.altitude_m))


def kinds(items: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [item for item in items if item["kind"] == kind]


async def make_staff(
    scenario: Scenario, actor: Actor, role: UserRole, category: str | None
) -> None:
    """An administrator grants ``role`` (and a specialty) through the CLI; a new login."""
    assert await grant_role(scenario.settings, email=actor.email, role=role) == EXIT_OK
    if category is not None:
        granted = await change_specialty(
            scenario.settings, email=actor.email, category=category, grant=True
        )
        assert granted == EXIT_OK
    await login(scenario.recorder, actor)


# --- 1. A private profile ---------------------------------------------------------------------


async def step_1_private_profile(scenario: Scenario) -> None:
    recorder, stack = scenario.recorder, scenario.stack
    accounts = (
        ("a", scenario.p1, stack.p1, "ayse", "Ayşe Yılmaz"),
        ("b", scenario.p2, stack.p2, "mehmet", "Mehmet Demir"),
        ("m", scenario.p1, stack.p1, "m_deniz", "Deniz Şahin"),
        ("e", scenario.p1, stack.p1, "elif", "Elif Kaya"),
    )
    for key, http, server, prefix, display_name in accounts:
        scenario.actors[key] = await register(
            recorder,
            http,
            server,
            email=unique_email(prefix),
            username=unique_username(prefix),
            display_name=display_name,
        )
    await make_staff(scenario, scenario.m, UserRole.MODERATOR, None)
    await make_staff(scenario, scenario.e, UserRole.EXPERT, "tree")
    a, b = scenario.a, scenario.b
    settings = await recorder.patch(
        "/settings",
        viewer=a,
        json_body={
            "profile_visibility": "private",
            "location_precision": "generalized",
            "messages_from": "followers",
        },
    )
    assert (
        settings["profile_visibility"],
        settings["location_precision"],
        settings["messages_from"],
    ) == ("private", "generalized", "followers")
    assert (await scenario.home(b)) == []
    for viewer in (b, None):
        for resource in ("posts", "journal", "badges"):
            refused = await recorder.get(
                f"/users/{a.user_id}/{resource}", viewer=viewer, expected=404
            )
            assert refused["code"] == "user_not_found", refused


# --- 2. A follow request ----------------------------------------------------------------------


async def step_2_follow_request(scenario: Scenario) -> None:
    recorder, a, b = scenario.recorder, scenario.a, scenario.b
    assert await recorder.put(f"/users/{a.user_id}/follow", viewer=b) == {"status": "pending"}
    requests = await recorder.get("/me/follow-requests", viewer=a)
    assert [item["user"] for item in requests["items"]] == [public_user(b)]
    await recorder.post(f"/me/follow-requests/{b.user_id}/accept", viewer=a, expected=204)

    async def notified() -> bool:
        requested = kinds(await scenario.inbox(a), "follow_request")
        accepted = kinds(await scenario.inbox(b), "follow_accepted")
        return bool(requested and accepted)

    await scenario.timings.projection("follow notifications", notified)
    (requested,) = kinds(await scenario.inbox(a), "follow_request")
    assert requested["actor"] == public_user(b)
    (accepted,) = kinds(await scenario.inbox(b), "follow_accepted")
    assert accepted["actor"] == public_user(a)
    profile_a = await recorder.get(f"/users/{a.user_id}", viewer=b)
    assert (profile_a["follower_count"], profile_a["viewer_follow_status"]) == (1, "accepted")
    profile_b = await recorder.get(f"/users/{b.user_id}", viewer=b)
    assert profile_b["following_count"] == 1
    # Step 1's 404 checks ran while A was private; the explore checks need a public author.
    public = await recorder.patch("/settings", viewer=a, json_body={"profile_visibility": "public"})
    assert public["profile_visibility"] == "public"


# --- 3. Observation, photo post, share-post caption and the EXIF mismatch ----------------------


async def submit_pine(
    scenario: Scenario, *, seed: int, exif_point: RawPoint, at: RawPoint, note: str
) -> str:
    """A submits a Kızılçam photographed at ``exif_point`` and located at ``at``."""
    media_id = await scenario.upload(scenario.a, "observation", photo(seed, exif_point))
    body = submission_body(
        uuid.UUID(media_id),
        latitude=at.latitude,
        longitude=at.longitude,
        altitude_m=at.altitude_m,
        category_code="tree",
        suggested_species_id=str(scenario.pine.id),
        observed_at=(datetime.now(UTC) - timedelta(hours=2)).isoformat(),
        note=note,
    )
    submitted = await scenario.recorder.post(
        "/observations", viewer=scenario.a, expected=202, json_body=body
    )
    assert submitted["status"] == "pending"
    observation_id: str = submitted["id"]
    return observation_id


async def wait_for_status(scenario: Scenario, observation_id: str, wanted: str) -> None:
    async def reached() -> bool:
        current = await scenario.recorder.get(f"/observations/{observation_id}", viewer=scenario.a)
        assert current["status"] in {"pending", "processing", wanted}, current["status"]
        return bool(current["status"] == wanted)

    await scenario.timings.projection(f"observation {wanted}", reached)


async def observation_projected(scenario: Scenario, observation_id: str) -> None:
    """Every consumer of ``observation.verified`` claimed the observation's event."""
    (verified_event,) = await event_ids(
        scenario.session, aggregate_id=uuid.UUID(observation_id), event_type="observation.verified"
    )

    async def claimed() -> bool:
        return await claimed_by(scenario.session, verified_event) >= VERIFIED_CONSUMERS

    await scenario.timings.projection("observation projections", claimed)


async def assert_post_photo(scenario: Scenario, media: dict[str, Any], media_id: str) -> None:
    """A post photo: presigned private URLs with an expiry, EXIF-free WebP, original gone."""
    assert media["expires_at"] is not None
    for url, side in ((media["thumb_url"], THUMB_SIDE), (media["display_url"], DISPLAY_SIDE)):
        assert is_presigned_private_url(url), url
        await assert_metadata_free_webp(url, longest_side=side)
    objects = await media_objects(scenario.session, uuid.UUID(media_id))
    scenario.media[f"post:{media_id}"] = objects

    async def original_gone() -> bool:
        asset = await media_state(scenario.session, uuid.UUID(media_id))
        return (
            asset.original_purged_at is not None
            and await stored_buckets(objects.original_key) == set()
        )

    await scenario.timings.projection("post photo original purged", original_gone)
    asset = await media_state(scenario.session, uuid.UUID(media_id))
    assert asset.attached_at is not None
    assert not asset.has_exif


async def step_3_posts_reach_the_follower(scenario: Scenario) -> None:
    recorder, a, b = scenario.recorder, scenario.a, scenario.b
    joined = await recorder.post(f"/contests/{scenario.contest_slug}/join", viewer=a)
    assert joined["joined"] is True
    observation_id = await submit_pine(
        scenario,
        seed=4101,
        exif_point=P_OBS,
        at=P_OBS,
        note="Yuntdağ eteklerinde yaşlı bir ağaç.",
    )
    scenario.ids["observation"] = observation_id
    await wait_for_status(scenario, observation_id, "verified")
    await observation_projected(scenario, observation_id)
    observation_media = await scalar(
        scenario.session,
        "SELECT media_id FROM observations WHERE id = :o",
        o=uuid.UUID(observation_id),
    )
    scenario.media["observation"] = await media_objects(scenario.session, observation_media)

    post_media = await scenario.upload(a, "post", photo(4102, P_POST))
    card = await recorder.post(
        "/posts",
        viewer=a,
        expected=201,
        json_body={
            "kind": "photo",
            "body": "Sabah sisinde kızılçamlar.",
            "visibility": "followers",
            "media_ids": [post_media],
        },
    )
    photo_post = card["post"]["id"]
    scenario.ids["photo_post"] = photo_post
    scenario.ids["post_media"] = post_media

    async def both_in_home() -> bool:
        items = await scenario.home(b)
        share = [
            item
            for item in items
            if item["observation"] and item["observation"]["id"] == observation_id
        ]
        if share:
            scenario.ids["share_post"] = share[0]["post"]["id"]
        return bool(share) and photo_post in {item["post"]["id"] for item in items}

    await scenario.timings.projection("posts in the follower's home", both_in_home)
    items = {item["post"]["id"]: item for item in await scenario.home(b)}
    share_item = items[scenario.ids["share_post"]]
    assert share_item["author"] == public_user(a)
    assert share_item["observation"]["location"] == generalized_location(P_OBS)
    photo_item = items[photo_post]
    assert photo_item["post"]["visibility"] == "followers"
    assert photo_item["observation"] is None
    (media,) = photo_item["media"]
    await assert_post_photo(scenario, media, post_media)

    async def share_in_explore() -> bool:
        return scenario.ids["share_post"] in await scenario.explore_ids()

    await scenario.timings.projection("share post in anonymous explore", share_in_explore)
    assert photo_post not in await scenario.explore_ids()
    captioned = await recorder.patch(
        f"/posts/{scenario.ids['share_post']}",
        viewer=a,
        json_body={"body": "Gövdesi reçineli, dalları rüzgârda eğilmiş."},
    )
    assert captioned["post"]["body"] == "Gövdesi reçineli, dalları rüzgârda eğilmiş."
    assert captioned["observation"]["location"] == generalized_location(P_OBS)
    await step_3_exif_mismatch(scenario)


async def step_3_exif_mismatch(scenario: Scenario) -> None:
    """A photo taken ~200 km from the submitted point goes to expert review (contract 16.7)."""
    review_id = await submit_pine(
        scenario,
        seed=4103,
        exif_point=P_FAR,
        at=P_REVIEW,
        note="Kuzeyde gördüğüm bir kızılçam.",
    )
    scenario.ids["review_observation"] = review_id
    await wait_for_status(scenario, review_id, "expert_review")
    queue = await scenario.recorder.get("/review/queue", viewer=scenario.e)
    (item,) = [entry for entry in queue["items"] if entry["observation_id"] == review_id]
    assert REASON_EXIF_LOCATION_MISMATCH in item["reasons"]
    assert item["exif_distance_km"] == 200
    detail = await scenario.recorder.get(f"/review/observations/{review_id}", viewer=scenario.e)
    assert detail["exif_distance_km"] == 200


# --- 4. Reactions -----------------------------------------------------------------------------


async def step_4_reactions(scenario: Scenario) -> None:
    recorder, a, b = scenario.recorder, scenario.a, scenario.b
    post = scenario.ids["photo_post"]
    liked = await recorder.put(f"/posts/{post}/like", viewer=b)
    assert liked == {"liked": True, "like_count": 1}
    comment = await recorder.post(
        f"/posts/{post}/comments",
        viewer=b,
        expected=201,
        json_body={"body": "Işık çok güzel düşmüş."},
    )
    saved = await recorder.put(f"/posts/{post}/bookmark", viewer=b)
    assert saved == {"bookmarked": True, "bookmark_count": 1}
    reply = await recorder.post(
        f"/posts/{post}/comments",
        viewer=a,
        expected=201,
        json_body={"body": "Teşekkürler, gün doğarken çektim.", "parent_id": comment["id"]},
    )
    assert reply["parent_id"] == comment["id"]
    await recorder.delete(f"/posts/{post}/like", viewer=b)
    assert await recorder.put(f"/posts/{post}/like", viewer=b) == {"liked": True, "like_count": 1}
    species = await recorder.put(f"/species/{scenario.anemone.id}/bookmark", viewer=b)
    assert species == {"bookmarked": True}

    counters = await scalar(
        scenario.session,
        "SELECT ARRAY[like_count, comment_count, bookmark_count] FROM posts WHERE id = :p",
        p=uuid.UUID(post),
    )
    assert list(counters) == [1, 2, 1]
    items = {item["post"]["id"]: item for item in await scenario.home(b)}
    shown = items[post]["post"]
    assert (shown["like_count"], shown["comment_count"], shown["bookmark_count"]) == (1, 2, 1)
    assert (shown["liked_by_me"], shown["bookmarked_by_me"]) == (True, True)

    likes = await event_ids(scenario.session, aggregate_id=uuid.UUID(post), event_type="post.liked")
    comments = await event_ids(
        scenario.session, aggregate_id=uuid.UUID(reply["id"]), event_type="comment.published"
    )
    assert len(likes) == 2
    assert len(comments) == 1

    async def delivered() -> bool:
        for event_id in (*likes, *comments):
            if "notifications" not in await claimed_by(scenario.session, event_id):
                return False
        return bool(kinds(await scenario.inbox(a), "post_commented"))

    await scenario.timings.projection("reaction notifications", delivered)
    a_inbox, b_inbox = await scenario.inbox(a), await scenario.inbox(b)
    assert [item["actor"] for item in kinds(a_inbox, "post_liked")] == [public_user(b)]
    assert [item["actor"] for item in kinds(a_inbox, "post_commented")] == [public_user(b)]
    assert [item["actor"] for item in kinds(b_inbox, "comment_replied")] == [public_user(a)]
    saved_items = await recorder.get("/me/saved", viewer=b)
    assert [(item["kind"], item["available"]) for item in saved_items["items"]] == [
        ("species", True),
        ("post", True),
    ]
    assert saved_items["items"][0]["species"]["id"] == str(scenario.anemone.id)
    assert saved_items["items"][1]["post"]["post"]["id"] == post


# --- 5. Direct messages -----------------------------------------------------------------------


async def deliver(
    scenario: Scenario, socket: Socket, what: str, send: Callable[[], Any]
) -> dict[str, Any]:
    """Send (``send`` returns the message) and wait for it on ``socket`` (at most 2 s)."""
    sent_at = time.perf_counter()
    message: dict[str, Any] = await send()
    arrival = await socket.wait_for(
        lambda item: item["type"] == "message" and item["message"]["id"] == message["id"],
        within=WS_DELIVERY_TARGET_SECONDS,
        what=what,
    )
    scenario.timings.delivered(what, sent_at, arrival)
    return arrival.item


async def assert_photo_is_b_only(scenario: Scenario, photo_message: dict[str, Any]) -> None:
    path = f"/messages/conversations/{scenario.ids['conversation']}/messages/{photo_message['id']}"
    shown = await scenario.recorder.get(path, viewer=scenario.b)
    attachment = shown["attachment"]
    assert attachment["status"] == "ready"
    image = attachment["image"]
    assert image["expires_at"] is not None
    for url, side in ((image["thumb_url"], THUMB_SIDE), (image["display_url"], DISPLAY_SIDE)):
        assert is_presigned_private_url(url), url
        await assert_metadata_free_webp(url, longest_side=side)
    refused = await scenario.recorder.get(path, viewer=scenario.m, expected=404)
    assert refused["code"] == "conversation_not_found"
    anonymous = await scenario.recorder.get(path, viewer=None, expected=401)
    assert anonymous["code"] == "authentication_required"
    if scenario.s3.enforces_policies:
        unsigned = urlunsplit(urlsplit(image["display_url"])._replace(query=""))
        assert (await fetch(unsigned)).status_code == 403


async def step_5_direct_messages(scenario: Scenario) -> None:
    recorder, a, b = scenario.recorder, scenario.a, scenario.b
    socket_a, _ = await Socket.open(recorder, a)
    socket_b, _ = await Socket.open(recorder, b)
    scenario.sockets["a"] = socket_a
    opened = await recorder.post(
        "/messages/conversations", viewer=b, expected=201, json_body={"user_id": str(a.user_id)}
    )
    scenario.ids["conversation"] = opened["id"]
    card = await deliver(
        scenario,
        socket_b,
        "observation card",
        lambda: scenario.send(
            a, kind="observation_card", observation_id=scenario.ids["observation"]
        ),
    )
    observation = card["message"]["attachment"]["observation"]
    assert observation["location"] == generalized_location(P_OBS)
    assert observation["observer"] == public_user(a)
    dm_media = await scenario.upload(a, "message", photo(4104, P_POST))
    photo_item = await deliver(
        scenario,
        socket_b,
        "photo message",
        lambda: scenario.send(a, kind="image", media_id=dm_media),
    )
    scenario.media["message"] = await media_objects(scenario.session, uuid.UUID(dm_media))
    await assert_photo_is_b_only(scenario, photo_item["message"])

    await socket_b.close()
    missed = await scenario.send(a, kind="text", body="Yarın sabah Spil'e çıkıyor musun?")
    assert socket_b.acked is not None
    polled = await recorder.get("/messages/sync", viewer=b, cursor=socket_b.acked)
    assert [(item["type"], item["message"]["id"]) for item in polled["items"]] == [
        ("message", missed["id"])
    ]
    framed = [item["message"]["id"] for item in socket_b.items("message")]
    history = await recorder.get(f"/messages/conversations/{opened['id']}/messages", viewer=b)
    assert [item["id"] for item in reversed(history["items"])] == [*framed, missed["id"]]

    async def notified() -> bool:
        return bool(kinds(await scenario.inbox(b), "message_received"))

    await scenario.timings.projection("message notification", notified)
    sent_at = time.perf_counter()
    read = await recorder.post(
        f"/messages/conversations/{opened['id']}/read",
        viewer=b,
        json_body={"up_to_seq": missed["seq"]},
    )
    assert read == {"last_read_seq": missed["seq"], "unread_count": 0}
    arrival = await socket_a.wait_for(
        lambda item: item["type"] == "read" and item["counterpart_last_read_seq"] == missed["seq"],
        within=WS_DELIVERY_TARGET_SECONDS,
        what="the read receipt",
    )
    scenario.timings.delivered("read receipt", sent_at, arrival)
    assert await recorder.get("/messages/unread-count", viewer=b) == {
        "conversations": 0,
        "messages": 0,
    }
    (notice,) = kinds(await scenario.inbox(b), "message_received")
    assert notice["read_at"] is not None
    assert notice["actor"] == public_user(a)
    reply = await deliver(
        scenario,
        socket_a,
        "reply",
        lambda: scenario.send(b, kind="text", body="Evet, saat yedide buluşalım."),
    )
    scenario.ids["reply"] = reply["message"]["id"]
    scenario.sockets["b"], _ = await Socket.open(recorder, b, cursor=polled["cursor"])
    await assert_no_raw_location_in_redis(scenario.redis, REDIS_POINTS)


# --- 6. Reports, a block and moderation -------------------------------------------------------


async def step_6_reports_and_block(scenario: Scenario) -> None:
    recorder, a, b = scenario.recorder, scenario.a, scenario.b
    abuse = await deliver(
        scenario,
        scenario.sockets["a"],
        "abusive message",
        lambda: scenario.send(b, kind="text", body=ABUSIVE_TEXT),
    )
    abuse_id = abuse["message"]["id"]
    note = await recorder.post(
        "/posts",
        viewer=b,
        expected=201,
        json_body={"kind": "note", "body": "Gediz Deltası'nda bu sabah flamingo saydık."},
    )
    note_id = note["post"]["id"]
    assert note["post"]["status"] == "published"
    scenario.ids["note"] = note_id

    async def note_in_explore() -> bool:
        return note_id in await scenario.explore_ids()

    await scenario.timings.projection("note in anonymous explore", note_in_explore)
    message_report = await recorder.post(
        "/reports",
        viewer=a,
        expected=202,
        json_body={"target_type": "message", "target_id": abuse_id, "reason": "harassment"},
    )
    note_report = await recorder.post(
        "/reports",
        viewer=a,
        expected=202,
        json_body={"target_type": "post", "target_id": note_id, "reason": "spam"},
    )
    await recorder.put(f"/users/{b.user_id}/block", viewer=a, expected=204)
    await assert_block_separates(scenario)
    await moderate(scenario, message_report["id"], note_report["id"], abuse_id, note_id)
    held = await recorder.post(
        "/posts", viewer=b, expected=201, json_body={"kind": "note", "body": MAP_LINK_NOTE}
    )
    assert held["post"]["status"] == "held"
    await recorder.get(f"/posts/{held['post']['id']}", viewer=None, expected=404)
    queue = await recorder.get("/admin/reports", viewer=scenario.m)
    system = [item for item in queue["items"] if item["target_id"] == held["post"]["id"]]
    assert [(item["source"], item["rule_name"], item["status"]) for item in system] == [
        ("system", "coordinate_disclosure", "open")
    ]
    await assert_no_raw_location_in_redis(scenario.redis, REDIS_POINTS)


async def assert_block_separates(scenario: Scenario) -> None:
    recorder, a, b = scenario.recorder, scenario.a, scenario.b
    assert (await recorder.get(f"/users/{a.user_id}", viewer=a))["follower_count"] == 0
    assert (await recorder.get(f"/users/{b.user_id}", viewer=b))["following_count"] == 0
    for viewer, other in ((a, b), (b, a)):
        refused = await recorder.get(f"/users/{other.user_id}", viewer=viewer, expected=404)
        assert refused["code"] == "user_not_found"
    # Neither home shows the other's posts (B's sparse home and A's are filled from explore,
    # where both have public posts).
    a_posts = {scenario.ids["photo_post"], scenario.ids["share_post"]}
    assert not a_posts & {item["post"]["id"] for item in await scenario.home(b)}
    assert scenario.ids["note"] not in {item["post"]["id"] for item in await scenario.home(a)}
    refused = await scenario.send(b, expected=403, kind="text", body="Neden engelledin?")
    assert refused["code"] == "messaging_not_allowed"
    refused = await scenario.send(a, expected=403, kind="text", body="Artık yazışmayalım.")
    assert refused["code"] == "messaging_not_allowed"
    await scenario.sockets["b"].assert_silent()


async def moderate(
    scenario: Scenario, message_report: str, note_report: str, abuse_id: str, note_id: str
) -> None:
    recorder, m = scenario.recorder, scenario.m
    queue = await recorder.get("/admin/reports", viewer=m)
    queued = {item["id"]: item for item in queue["items"]}
    assert {message_report, note_report} <= set(queued)
    assert queued[message_report]["target_type"] == "message"
    detail = await recorder.get(f"/admin/reports/{message_report}", viewer=m)
    assert detail["target"]["available"] is True
    assert detail["target"]["message"]["body"] == ABUSIVE_TEXT
    detail = await recorder.get(f"/admin/reports/{note_report}", viewer=m)
    assert detail["target"]["post"]["id"] == note_id

    resolved = await recorder.post(
        f"/admin/reports/{message_report}/resolve",
        viewer=m,
        json_body={"action": "remove_content"},
    )
    assert (resolved["action"], resolved["resolved_reports"]) == ("remove_content", 1)
    for viewer in (scenario.a, scenario.b):
        history = await recorder.get(
            f"/messages/conversations/{scenario.ids['conversation']}/messages", viewer=viewer
        )
        (removed,) = [item for item in history["items"] if item["id"] == abuse_id]
        assert (removed["deleted"], removed["body"], removed["attachment"]) == (True, None, None)
    status = (await recorder.get(f"/admin/reports/{message_report}", viewer=m))["report"]
    assert (status["status"], status["action"]) == ("actioned", "remove_content")

    await recorder.post(f"/admin/posts/{note_id}/remove", viewer=m, expected=204)

    async def dropped() -> bool:
        return note_id not in await scenario.explore_ids()

    await scenario.timings.projection("removed note leaves explore", dropped)
    store = TimelineStore(
        scenario.redis,
        key_prefix=scenario.settings.redis.key_prefix,
        settings=scenario.settings.feed,
    )
    assert (await scenario.redis.hgetall(store.post_key(uuid.UUID(note_id)))).get(
        b"deleted"
    ) != b"1"
    await recorder.post(f"/admin/posts/{note_id}/restore", viewer=m, expected=204)

    async def back() -> bool:
        return note_id in await scenario.explore_ids()

    await scenario.timings.projection("restored note back in explore", back)
    mine = await recorder.get("/me/reports", viewer=scenario.a)
    states = {item["id"]: item["status"] for item in mine["items"]}
    assert states == {message_report: "actioned", note_report: "actioned"}


# --- 7. Freeze and reactivation ---------------------------------------------------------------


async def step_7_freeze(scenario: Scenario) -> None:
    recorder, a = scenario.recorder, scenario.a
    share_post = scenario.ids["share_post"]
    await recorder.post(
        "/account/freeze", viewer=a, expected=204, json_body={"password": a.password}
    )
    frozen_at = time.perf_counter()
    socket = scenario.sockets.pop("a")
    closed_at = await socket.wait_closed(within=SOCKET_CLOSE_TARGET_SECONDS)
    scenario.timings.projections["socket closed after the freeze"] = round(closed_at - frozen_at, 3)
    assert socket.close_code == 4401, (socket.close_code, socket.close_reason)
    revoked = await recorder.get("/auth/me", viewer=a, expected=401)
    assert revoked["code"] == "token_revoked"
    await recorder.call(
        "POST",
        "/auth/refresh",
        viewer=None,
        expected=401,
        json_body={"refresh_token": a.refresh_token},
        owner=a,
    )
    frozen = await recorder.post(
        "/auth/login",
        viewer=None,
        expected=403,
        json_body={"email": a.email, "password": a.password},
        owner=a,
    )
    assert frozen["code"] == "account_frozen"

    async def dropped() -> bool:
        return share_post not in await scenario.explore_ids()

    await scenario.timings.projection("frozen author leaves explore", dropped)
    for resource in ("journal", "badges"):
        await recorder.get(f"/users/{a.user_id}/{resource}", viewer=None, expected=404)
    reactivated = await recorder.post(
        "/auth/reactivate",
        viewer=None,
        json_body={"email": a.email, "password": a.password},
        owner=a,
    )
    a.keep_tokens(reactivated)

    async def back() -> bool:
        return share_post in await scenario.explore_ids()

    await scenario.timings.projection("reactivated author back in explore", back)


# --- 8. Account deletion ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BeforeDeletion:
    """What must survive A's deletion unchanged."""

    heatmap: list[Any]
    access_token: str


async def map_point_ids(scenario: Scenario) -> set[str]:
    points = await scenario.recorder.get(
        "/map/observations", viewer=None, bbox=bbox_around(P_OBS), zoom=15
    )
    return {point["observation_id"] for point in points.get("points", [])}


async def step_8_account_deletion(scenario: Scenario) -> None:
    recorder, a = scenario.recorder, scenario.a
    before = BeforeDeletion(
        heatmap=await heatmap_rows(scenario.session, scenario.pine.id),
        access_token=a.access_token,
    )
    assert before.heatmap
    assert scenario.ids["observation"] in await map_point_ids(scenario)
    deleted_from = recorder.position
    await recorder.post(
        "/account/delete", viewer=a, expected=204, json_body={"password": a.password}
    )
    (deleted_event,) = await event_ids(
        scenario.session, aggregate_id=a.user_id, event_type="user.deleted"
    )

    async def erased() -> bool:
        return "account" in await claimed_by(scenario.session, deleted_event)

    await scenario.timings.projection("account erasure", erased)
    await assert_database_erased(scenario, before)
    await assert_objects_erased(scenario)
    await assert_redis_erased(scenario)
    await assert_api_erased(scenario, before, deleted_from)


async def assert_database_erased(scenario: Scenario, before: BeforeDeletion) -> None:
    session, a = scenario.session, scenario.a
    state = await scalar(
        session,
        "SELECT ARRAY[status::text, coalesce(email, ''), (erased_at IS NOT NULL)::text] "
        "FROM users WHERE id = :u",
        u=a.user_id,
    )
    assert list(state) == ["deleted", "", "true"]
    assert await remaining_rows(session, a.user_id) == {}
    posts = [uuid.UUID(scenario.ids[key]) for key in ("photo_post", "share_post")]
    for table in ("posts", "likes", "comments", "bookmarks"):
        column = "id" if table == "posts" else "post_id"
        assert await count_rows(session, table, column, posts) == 0, table
    retained = await scalar(
        session,
        "SELECT ARRAY[status::text, coalesce(note, '<null>'), user_id::text] "
        "FROM observations WHERE id = :o AND deleted_at IS NULL",
        o=uuid.UUID(scenario.ids["observation"]),
    )
    assert list(retained) == ["verified", "<null>", str(a.user_id)]
    purged = await scalar(
        session,
        "SELECT count(*) FROM observations WHERE id = :o",
        o=uuid.UUID(scenario.ids["review_observation"]),
    )
    assert purged == 0
    assert await heatmap_rows(session, scenario.pine.id) == before.heatmap


async def assert_objects_erased(scenario: Scenario) -> None:
    """Post and message photos leave both buckets once the media GC ran; the retained
    observation keeps its derivatives but not its original or EXIF."""
    await purge_discarded_media(db.sessionmaker, batch_size=1000)
    gone = [scenario.media[f"post:{scenario.ids['post_media']}"], scenario.media["message"]]
    for objects in gone:
        for key in (objects.original_key, *(key for _b, key in objects.derivatives.values())):
            assert await stored_buckets(key) == set(), key
    kept = scenario.media["observation"]
    asset = await media_state(scenario.session, kept.media_id)
    assert asset.original_purged_at is not None
    assert not asset.has_exif
    assert await stored_buckets(kept.original_key) == set()
    for bucket, key in kept.derivatives.values():
        assert await stored_buckets(key) == {bucket}, key


async def assert_redis_erased(scenario: Scenario) -> None:
    redis, prefix, a = scenario.redis, scenario.settings.redis.key_prefix, scenario.a
    for kind in ("home", "author", "celeb"):
        assert await redis.exists(f"{prefix}:feed:{kind}:{a.user_id}") == 0, kind
    # One explore read, and one home read of the former follower: followers' homes are
    # cleaned lazily by their read path (contract 9.10 E1; B's sparse home was filled from
    # explore, so the share post was not only a home candidate when A blocked B).
    await scenario.explore_ids()
    assert not [item for item in await scenario.home(scenario.b) if item["author"] is None]
    # Timelines (rankings in feed:snap:* are not timelines: pages re-check every post).
    posts = {scenario.ids["photo_post"], scenario.ids["share_post"]}
    timelines = [f"{prefix}:feed:explore"]
    for pattern in (f"{prefix}:feed:home:*", f"{prefix}:feed:author:*"):
        timelines.extend([key async for key in redis_texts(redis, pattern)])
    for key in timelines:
        for post in posts:
            assert await redis.zscore(key, post) is None, (
                key,
                post,
                {name: str(actor.user_id) for name, actor in scenario.actors.items()},
            )
    state = await redis.get(AuthStateCache(redis, key_prefix=prefix, ttl_seconds=1).key(a.user_id))
    assert state in {None, AUTH_STATE_TOMBSTONE}
    await assert_no_raw_location_in_redis(redis, REDIS_POINTS)
    await assert_no_text_in_redis(redis, [a.username, a.display_name or "", a.email])


async def assert_api_erased(scenario: Scenario, before: BeforeDeletion, deleted_from: int) -> None:
    recorder, a, b = scenario.recorder, scenario.a, scenario.b
    saved = await recorder.get("/me/saved", viewer=b)
    assert [item["kind"] for item in saved["items"]] == ["species"]
    conversation = await recorder.get(
        f"/messages/conversations/{scenario.ids['conversation']}", viewer=b
    )
    assert conversation["counterpart"] is None
    history = await recorder.get(
        f"/messages/conversations/{scenario.ids['conversation']}/messages", viewer=b
    )
    mine = [item for item in history["items"] if item["is_mine"]]
    theirs = [item for item in history["items"] if not item["is_mine"]]
    assert [item["body"] for item in mine if not item["deleted"]] == [
        "Evet, saat yedide buluşalım."
    ]
    assert theirs
    assert all(item["deleted"] and item["body"] is None for item in theirs)
    assert scenario.ids["observation"] in await map_point_ids(scenario)
    old = await recorder.call(
        "GET",
        "/auth/me",
        viewer=None,
        expected=401,
        headers={"Authorization": f"Bearer {before.access_token}"},
    )
    assert old.json()["code"] == "token_revoked"
    await recorder.post(
        "/auth/login",
        viewer=None,
        expected=401,
        json_body={"email": a.email, "password": a.password},
        owner=a,
    )
    await recorder.get("/admin/reports", viewer=scenario.m)
    await recorder.get("/notifications", viewer=b)
    await recorder.get("/feed/explore", viewer=None)
    recorder.assert_absent([a.username, a.display_name or "", a.email], since=deleted_from)
    again = await register(
        recorder,
        scenario.p1,
        scenario.stack.p1,
        email=a.email,
        username=a.username,
        display_name=a.display_name,
    )
    assert again.user_id != a.user_id


# --- The scenario -----------------------------------------------------------------------------


async def test_the_phase_4_flow_from_a_private_profile_to_account_deletion(  # noqa: PLR0917
    stack: Stack,
    session: AsyncSession,
    redis: Redis,
    worker_resources: Settings,
    api_s3_backend: S3Backend,
    upload_to_presigned: UploadToPresigned,
    pine: SpeciesBrief,
    record_testsuite_property: Callable[[str, object], None],
) -> None:
    anemone = await create_anemone_coronaria(session)
    contest = await create_contest(
        session,
        slug=f"agac-dostlari-{uuid.uuid4().hex[:8]}",
        title="Ağaç Dostları Haftası",
        region_wkt=MANISA_WKT,
        categories=["tree"],
    )
    started = time.perf_counter()
    async with (
        httpx.AsyncClient(base_url=stack.p1.base_url, trust_env=False, timeout=30) as p1,
        httpx.AsyncClient(base_url=stack.p2.base_url, trust_env=False, timeout=30) as p2,
        httpx.AsyncClient(base_url=stack.p2.base_url, trust_env=False, timeout=30) as anonymous,
    ):
        scenario = Scenario(
            stack=stack,
            recorder=Recorder(anonymous),
            timings=Timings(stack),
            session=session,
            redis=redis,
            settings=worker_resources,
            s3=api_s3_backend,
            upload_to_presigned=upload_to_presigned,
            pine=pine,
            anemone=anemone,
            contest_slug=contest.slug,
            p1=p1,
            p2=p2,
        )
        try:
            await step_1_private_profile(scenario)
            await step_2_follow_request(scenario)
            await step_3_posts_reach_the_follower(scenario)
            await step_4_reactions(scenario)
            await step_5_direct_messages(scenario)
            await step_6_reports_and_block(scenario)
            await step_7_freeze(scenario)
            await step_8_account_deletion(scenario)
        finally:
            for socket in scenario.sockets.values():
                await socket.close()
    elapsed = time.perf_counter() - started

    # 9. Targets.
    timings = scenario.timings
    projection_seconds = round(timings.projection_seconds, 3)
    ws_p95 = round(timings.ws_delivery_seconds_p95, 3)
    record_testsuite_property("projection_seconds", projection_seconds)
    record_testsuite_property("ws_delivery_seconds_p95", ws_p95)
    record_testsuite_property("phase4_scenario_seconds", round(elapsed, 3))
    print(
        f"\nPhase 4: projections {timings.projections}\n"
        f"Phase 4: WebSocket deliveries {timings.deliveries}\n"
        f"Phase 4: scenario {elapsed:.1f} s"
    )
    assert projection_seconds <= PROJECTION_TARGET_SECONDS, timings.projections
    assert ws_p95 <= WS_DELIVERY_TARGET_SECONDS, timings.deliveries
    assert elapsed <= SCENARIO_BUDGET_SECONDS, elapsed

    # 10. Privacy of every body and frame, and of the processes' logs.
    scenario.recorder.assert_private(RAW_POINTS)
    stack.assert_clean_logs(
        ["ingested/", "uploads/", *(f"{p.latitude}" for p in RAW_POINTS), ABUSIVE_TEXT]
    )
