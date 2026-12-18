"""Photo posts (contract 15.5): processing into the private bucket without EXIF,
moderation, the reuse check, races between identical submissions, media hygiene
and their items in the home and explore feeds."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.core.config import Settings
from app.core.db import db
from app.core.storage import Bucket, object_storage
from app.modules.media import service as media_service
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset, MediaEmbedding
from app.modules.social.enums import ContentStatus
from app.modules.social.models import Post, PostMedia
from tests.factories.auth import create_user
from tests.factories.media import create_uploaded_media, image_bytes
from tests.factories.moderation import REJECT_ALL_IMAGES, REJECT_ALL_TEXT, REVIEW_ALL_IMAGES
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.integration.social.helpers import (
    API,
    create_photo_post,
    drain,
    events_of,
    headers,
    system_reports,
    upload_photo,
)
from tests.privacy import assert_no_raw_location

pytestmark = pytest.mark.usefixtures("counters_consistent")

_GPS = (SPIL_LATITUDE, SPIL_LONGITUDE, SPIL_ALTITUDE_M)


async def _asset(session: AsyncSession, media_id: uuid.UUID) -> MediaAsset:
    asset = await session.scalar(
        sa.select(MediaAsset)
        .where(MediaAsset.id == media_id)
        .options(undefer(MediaAsset.exif))
        .execution_options(populate_existing=True)
    )
    assert asset is not None
    await session.commit()
    return asset


async def _post_count(session: AsyncSession) -> int:
    count = await session.scalar(sa.select(sa.func.count()).select_from(Post))
    await session.commit()
    return int(count or 0)


async def test_a_photo_post_keeps_its_photos_private_and_without_exif(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    media_ids = [
        await create_uploaded_media(
            session, owner_id=author.id, purpose=MediaPurpose.POST, data=image_bytes(seed, gps=_GPS)
        )
        for seed in (11, 12)
    ]

    response = await create_photo_post(
        client, api_settings, author, media_ids, body="Kayada güneşlenen kertenkele."
    )

    card = response.json()
    assert card["post"]["kind"] == "photo"
    assert [photo["position"] for photo in card["media"]] == [0, 1]
    for photo in card["media"]:
        assert photo["expires_at"] is not None
        assert "X-Amz-Signature" in photo["thumb_url"]
        assert "X-Amz-Signature" in photo["display_url"]
        assert (photo["width"], photo["height"]) == (640, 480)
    assert_no_raw_location(card, latitude=_GPS[0], longitude=_GPS[1], altitude_m=_GPS[2])
    for media_id in media_ids:
        asset = await _asset(session, media_id)
        assert asset.status is MediaStatus.PROCESSED
        assert asset.exif is None
        assert asset.attached_at is not None
        assert asset.original_purged_at is not None
        assert {location["bucket"] for location in asset.variants.values()} == {
            Bucket.ORIGINALS.value
        }
        assert all(
            location["key"].startswith("derived/post/") for location in asset.variants.values()
        )
        assert str(author.id) not in str(asset.variants)
        assert await object_storage.head_object(Bucket.ORIGINALS, asset.object_key) is None
        embeddings = await session.scalar(
            sa.select(sa.func.count())
            .select_from(MediaEmbedding)
            .where(MediaEmbedding.media_id == media_id)
        )
        assert embeddings == 0
    await session.commit()
    events = await events_of(session, "post.state_changed")
    assert [event["change"] for event in events] == ["published"]


async def test_a_resubmission_answers_the_same_post(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    media_ids = [await upload_photo(session, author.id, seed=seed) for seed in (21, 22)]

    first = await create_photo_post(client, api_settings, author, media_ids)
    again = await create_photo_post(client, api_settings, author, media_ids, expect=200)

    assert again.json()["post"]["id"] == first.json()["post"]["id"]
    assert await _post_count(session) == 1


async def test_a_photo_used_by_the_callers_post_is_409_before_any_processing(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    used = await upload_photo(session, author.id, seed=31)
    await create_photo_post(client, api_settings, author, [used])
    fresh = await upload_photo(session, author.id, seed=32)
    before = await _asset(session, used)

    reordered = await create_photo_post(client, api_settings, author, [fresh, used], expect=409)

    assert reordered.json()["code"] == "media_already_used"
    # The fresh photo was never confirmed or processed; the used one is untouched.
    assert (await _asset(session, fresh)).status is MediaStatus.UPLOADED
    after = await _asset(session, used)
    assert (after.status, after.variants, after.attached_at) == (
        before.status,
        before.variants,
        before.attached_at,
    )
    assert await _post_count(session) == 1


@pytest.mark.parametrize("text_rules", [[REJECT_ALL_TEXT]])
async def test_the_reuse_check_answers_before_the_caption_is_moderated(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    used = await upload_photo(session, author.id, seed=33)
    await create_photo_post(client, api_settings, author, [used])
    fresh = await upload_photo(session, author.id, seed=34)

    response = await create_photo_post(
        client, api_settings, author, [fresh, used], body="Reddedilecek alt metin", expect=409
    )

    assert response.json()["code"] == "media_already_used"
    assert (await _asset(session, fresh)).status is MediaStatus.UPLOADED


async def test_another_users_photo_is_404_and_a_deleted_posts_photo_409(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    other = await create_user(session, settings=api_settings.security)
    theirs = await upload_photo(session, other.id, seed=41)
    await create_photo_post(client, api_settings, other, [theirs])
    mine = await upload_photo(session, author.id, seed=42)
    created = await create_photo_post(client, api_settings, author, [mine])
    deleted = await client.delete(
        f"{API}/posts/{created.json()['post']['id']}", headers=headers(api_settings, author)
    )
    assert deleted.status_code == 204

    stolen = await create_photo_post(client, api_settings, author, [theirs], expect=404)
    reused = await create_photo_post(client, api_settings, author, [mine], expect=409)
    unconfirmed = await upload_photo(session, other.id, seed=43)
    foreign = await create_photo_post(client, api_settings, author, [unconfirmed], expect=404)

    assert stolen.json()["code"] == "media_not_found"
    assert reused.json()["code"] == "media_already_used"
    assert foreign.json()["code"] == "media_not_found"
    assert (await _asset(session, unconfirmed)).status is MediaStatus.UPLOADED
    # The deleted post's photo was discarded with the post (no open report).
    assert (await _asset(session, mine)).status is MediaStatus.DELETED


async def test_an_unprocessable_image_is_422_and_discards_the_requests_photos(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    good = await upload_photo(session, author.id, seed=51)
    broken = await create_uploaded_media(
        session,
        owner_id=author.id,
        purpose=MediaPurpose.POST,
        data=image_bytes(52, fmt="PNG"),
        content_type="image/jpeg",
    )

    response = await create_photo_post(client, api_settings, author, [good, broken], expect=422)

    assert response.json()["code"] == "invalid_image"
    for media_id in (good, broken):
        assert (await _asset(session, media_id)).status is MediaStatus.DELETED
    assert await _post_count(session) == 0


@pytest.mark.parametrize("image_rules", [[REJECT_ALL_IMAGES]])
async def test_a_rejected_photo_is_422_stores_nothing_and_discards_the_photos(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    media_id = await upload_photo(session, author.id, seed=61)

    response = await create_photo_post(client, api_settings, author, [media_id], expect=422)

    assert response.json()["code"] == "content_rejected"
    assert response.json()["rule"] == "reject_all_images"
    assert (await _asset(session, media_id)).status is MediaStatus.DELETED
    assert await _post_count(session) == 0


@pytest.mark.parametrize("image_rules", [[REVIEW_ALL_IMAGES]])
async def test_a_doubtful_photo_holds_the_post(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    viewer = await create_user(session, settings=api_settings.security)
    media_id = await upload_photo(session, author.id, seed=62)

    response = await create_photo_post(client, api_settings, author, [media_id])

    post_id = response.json()["post"]["id"]
    assert response.json()["post"]["status"] == "held"
    assert len(await system_reports(session, post_id)) == 1
    hidden = await client.get(f"{API}/posts/{post_id}", headers=headers(api_settings, viewer))
    assert hidden.status_code == 404
    assert (await _asset(session, media_id)).attached_at is not None
    stored = await session.scalar(sa.select(Post.status).where(Post.id == uuid.UUID(post_id)))
    assert stored is ContentStatus.HELD


async def test_identical_concurrent_submissions_create_one_post(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    media_ids = [await upload_photo(session, author.id, seed=seed) for seed in (71, 72)]
    payload = {"kind": "photo", "media_ids": [str(media_id) for media_id in media_ids]}

    responses = await asyncio.gather(
        *(
            client.post(f"{API}/posts", json=payload, headers=headers(api_settings, author))
            for _ in range(2)
        )
    )

    assert sorted(response.status_code for response in responses) in ([200, 201], [201, 201])
    ids = {response.json()["post"]["id"] for response in responses}
    assert len(ids) == 1
    assert await _post_count(session) == 1
    links = await session.scalar(sa.select(sa.func.count()).select_from(PostMedia))
    assert links == 2


def _create_together(monkeypatch: pytest.MonkeyPatch, parties: int = 2) -> None:
    """Hold every ``service.create_post`` until ``parties`` submissions reached it: all
    passed the reuse check and processed their photos before any of them writes."""
    from app.modules.social import service as social_service  # noqa: PLC0415

    barrier = asyncio.Barrier(parties)
    original = social_service.create_post

    async def together(*args: object, **kwargs: object) -> object:
        await asyncio.wait_for(barrier.wait(), timeout=10)
        return await original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(social_service, "create_post", together)


async def test_a_lost_race_for_a_photo_answers_409_and_discards_only_unattached_photos(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[A] and [A, C] submitted together (contract 15.5 step 4): the winner attaches A;
    the loser meets ``uq_post_media_media_id``, reruns the reuse check (409, A belongs
    to another post) and discards C, while the winner's A stays attached."""
    from app.modules.social import service as social_service  # noqa: PLC0415

    author = await create_user(session, settings=api_settings.security)
    shared = await upload_photo(session, author.id, seed=81)
    extra = await upload_photo(session, author.id, seed=82)
    auth = headers(api_settings, author)
    original = social_service.create_post
    double_ready, single_inserted = asyncio.Event(), asyncio.Event()

    async def single_first(*args: object, **kwargs: Any) -> object:
        # Both passed the reuse check; [A] inserts first and [A, C] meets its row.
        if len(kwargs["media_ids"]) == 1:
            await asyncio.wait_for(double_ready.wait(), timeout=10)
            try:
                return await original(*args, **kwargs)  # type: ignore[arg-type]
            finally:
                single_inserted.set()
        double_ready.set()
        await asyncio.wait_for(single_inserted.wait(), timeout=10)
        return await original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(social_service, "create_post", single_first)

    single, double = await asyncio.gather(
        client.post(
            f"{API}/posts", json={"kind": "photo", "media_ids": [str(shared)]}, headers=auth
        ),
        client.post(
            f"{API}/posts",
            json={"kind": "photo", "media_ids": [str(shared), str(extra)]},
            headers=auth,
        ),
    )

    assert single.status_code == 201, single.text
    assert (double.status_code, double.json()["code"]) == (409, "media_already_used")
    assert await _post_count(session) == 1
    winner = await _asset(session, shared)
    assert winner.status is MediaStatus.PROCESSED
    assert winner.attached_at is not None
    loser = await _asset(session, extra)
    assert loser.status is MediaStatus.DELETED
    assert loser.attached_at is None


async def test_identical_submissions_that_race_to_the_insert_answer_the_winners_post(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both identical submissions reach the insert: the loser answers 200 with the
    winner's post (an idempotent re-submit) and nothing is discarded."""
    author = await create_user(session, settings=api_settings.security)
    media_ids = [await upload_photo(session, author.id, seed=seed) for seed in (83, 84)]
    payload = {"kind": "photo", "media_ids": [str(media_id) for media_id in media_ids]}
    _create_together(monkeypatch)

    responses = await asyncio.gather(
        *(
            client.post(f"{API}/posts", json=payload, headers=headers(api_settings, author))
            for _ in range(2)
        )
    )

    assert sorted(response.status_code for response in responses) == [200, 201]
    assert len({response.json()["post"]["id"] for response in responses}) == 1
    for media_id in media_ids:
        asset = await _asset(session, media_id)
        assert asset.status is MediaStatus.PROCESSED
        assert asset.attached_at is not None


async def test_a_failed_submission_leaves_its_photos_to_the_orphan_job(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    uploaded = await upload_photo(session, author.id, seed=81)
    unknown = uuid.uuid4()

    response = await create_photo_post(
        client, api_settings, author, [uploaded, unknown], expect=404
    )

    assert response.json()["code"] == "media_not_found"
    asset = await _asset(session, uploaded)
    assert (asset.status, asset.attached_at) == (MediaStatus.PROCESSED, None)
    await session.execute(
        sa.update(MediaAsset)
        .where(MediaAsset.id == uploaded)
        .values(created_at=datetime.now(UTC) - timedelta(days=2))
    )
    await session.commit()
    discarded = await media_service.discard_orphaned_media(
        db.sessionmaker, created_before=datetime.now(UTC) - timedelta(days=1), batch_size=10
    )
    assert discarded == 1
    assert (await _asset(session, uploaded)).status is MediaStatus.DELETED


async def test_photo_posts_reach_home_and_explore_with_their_photos(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    follower = await create_user(session, settings=api_settings.security)
    reader = headers(api_settings, follower)
    assert (await client.put(f"{API}/users/{author.id}/follow", headers=reader)).is_success
    # The follower's home timeline exists before the posts (fan-out only
    # writes into existing timelines).
    assert (await client.get(f"{API}/feed", headers=reader)).status_code == 200
    public = await create_photo_post(
        client, api_settings, author, [await upload_photo(session, author.id, seed=11)]
    )
    followers_only = await create_photo_post(
        client,
        api_settings,
        author,
        [await upload_photo(session, author.id, seed=12)],
        visibility="followers",
    )
    public_id = public.json()["post"]["id"]
    followers_id = followers_only.json()["post"]["id"]
    await drain(api_settings)

    home = await client.get(f"{API}/feed", headers=reader)
    explore = await client.get(f"{API}/feed/explore")

    assert (home.status_code, explore.status_code) == (200, 200)
    home_items = {item["post"]["id"]: item for item in home.json()["items"]}
    assert set(home_items) == {public_id, followers_id}
    explore_ids = [item["post"]["id"] for item in explore.json()["items"]]
    assert public_id in explore_ids
    assert followers_id not in explore_ids
    for item in home_items.values():
        (photo,) = item["media"]
        assert photo["thumb_url"]
        assert photo["display_url"]
        assert photo["expires_at"]
        assert item["observation"] is None
    for document in (home.json(), explore.json()):
        assert_no_raw_location(
            document, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
        )
