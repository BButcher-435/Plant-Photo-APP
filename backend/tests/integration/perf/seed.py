"""The data set of the latency and load tests (design contract sections 12, 15.12, 15.13).

Seeded straight into PostgreSQL through the factories and multi-row inserts
(no HTTP): 50 species (rarity below 0.5), 200 authors with 2,000 public
observation posts (one per minute going back from now), 1,000 photo posts
with 1 to 4 photos each and 334 note posts (about 30 % and 10 % of the 3,334
posts, created over the same period and liked by 2 to 10 users each, so that
the first pages of home and explore mix the three kinds), 5,000 public map points in
total (the observation posts' observations plus 3,000 more), 20,000
``heatmap_cells`` rows across the 50 species and viewers who follow 150 of
the authors. 450 photo posts are followers-only, all of them by followed
authors (the viewers are accepted followers of their authors); every photo is
a processed, attached ``post`` asset whose derivatives live in the private
bucket, so the feed signs every photo URL it returns (contract 15.2: the
signing cost is part of the measurement). Exactly one followed author is a
celebrity (contract section 12), whatever the number of viewers: every
followed author has one accepted follower per viewer, the first one
:data:`CELEBRITY_FANS` more (the fans, who also like the recent posts), and
the threshold (:func:`celebrity_threshold`, which the tests set as
``feed.celebrity_follower_threshold``) lies in between, so the feed pulls the
celebrity's posts at read time and pushes everybody else's.

Everything is deterministic (a fixed random seed). The map points lie on a
regular grid inside :data:`POINTS_AREA` (around Manisa and Izmir), the
heatmap cells inside :data:`HEAT_AREA` (the Aegean region); the tests draw
their viewports from those areas.
"""

# Turkish post texts: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

import random
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import h3
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings, get_settings
from app.core.enums import ContentVisibility, LocationVisibility, UserRole
from app.core.orm import uuid7
from app.core.security import AccessTokenCodec
from app.core.storage import Bucket
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User, UserProfile
from app.modules.map.models import HeatmapCell
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.observations.enums import LocationSource, ObservationStatus, VerificationMethod
from app.modules.observations.geo import generalize_location, point_wkb
from app.modules.observations.models import Observation
from app.modules.social.enums import ContentStatus, FollowStatus, PostKind
from app.modules.social.models import Follow, Like, Post, PostMedia
from tests.factories.auth import DEFAULT_PASSWORD, password_hash
from tests.factories.feed import bulk_observation_posts
from tests.factories.species import create_species

SEED: Final = 20261216
SPECIES_COUNT: Final = 50
AUTHOR_COUNT: Final = 200
POSTS_PER_AUTHOR: Final = 10
FOLLOWED_AUTHORS: Final = 150
POINT_COUNT: Final = 5_000
HEATMAP_ROWS: Final = 20_000
# Extra accepted followers of the celebrity (the default threshold, 10,000, would
# need far more rows than the tests are about).
CELEBRITY_FANS: Final = 50
CATEGORIES: Final = ("flower", "tree", "plant", "insect", "animal", "rock", "mountain")
# Photo and note posts (contract 15.13): 5 photo posts per author (1-4 photos each); of a
# followed author's photo posts those at even positions are followers-only (450 in all).
PHOTO_POSTS_PER_AUTHOR: Final = 5
MAX_PHOTOS_PER_POST: Final = 4
NOTE_POSTS: Final = 334
# Photo and note posts are spread over the observation posts' period (one observation post
# per minute going back from now), each liked by 2-10 of the fans; species rarities stay
# below MAX_RARITY (most observations are of common species). With the default ranking
# weights the first pages of home and explore then mix the three kinds (rare observations
# at one per minute would fill them otherwise).
POST_SPAN: Final = timedelta(minutes=AUTHOR_COUNT * POSTS_PER_AUTHOR)
LIKES_PER_POST: Final = (2, 10)
MAX_RARITY: Final = 0.5
PHOTO_SIZE: Final = (1280, 960)
NOTE_BODIES: Final = (
    "Bu sabah derenin kenarında yürüdük, kuşlar çok hareketliydi.",
    "Yaylada ilk çiğdemler açmış, fotoğraflarını yakında paylaşacağım.",
    "Kumsalda yuvalama alanlarının çevresi şeritle ayrılmış.",
)

# The map point grid: (latitude, longitude) of its first point, the step in degrees and
# the points per column (latitude steps); 5,000 points fill 100 x 50 steps.
POINT_GRID_ORIGIN: Final = (38.30, 27.20)
POINT_GRID_STEP: Final = 0.01
POINT_GRID_WIDTH: Final = 100
# Areas as (min_lon, min_lat, max_lon, max_lat).
POINTS_AREA: Final = (27.20, 38.30, 27.70, 39.30)
HEAT_AREA: Final = (26.00, 37.00, 30.00, 40.00)
# Heatmap rows per species and resolution (400 per species, 20,000 in all).
HEAT_ROWS_PER_RESOLUTION: Final = {4: 20, 5: 80, 6: 300}
INSERT_BATCH: Final = 2_000
ANALYZED_TABLES: Final = (
    "observations",
    "posts",
    "post_media",
    "media_assets",
    "likes",
    "follows",
    "heatmap_cells",
    "users",
    "user_profiles",
)


@dataclass(frozen=True, slots=True)
class PerfWorld:
    """What the seed created (``post_count``: observation posts)."""

    viewer_ids: list[uuid.UUID]
    author_ids: list[uuid.UUID]
    celebrity_id: uuid.UUID
    species_ids: list[uuid.UUID]
    post_count: int
    point_count: int
    heatmap_rows: int
    photo_posts: int = 0
    followers_only_photo_posts: int = 0
    post_photos: int = 0
    note_posts: int = 0


@dataclass(frozen=True, slots=True)
class PhotoAndNotePosts:
    """What :func:`create_photo_and_note_posts` created."""

    photo_posts: int
    followers_only: int
    photos: int
    notes: int
    likes: int


async def _insert(session: AsyncSession, model: Any, rows: Sequence[dict[str, Any]]) -> None:
    for start in range(0, len(rows), INSERT_BATCH):
        await session.execute(sa.insert(model), list(rows[start : start + INSERT_BATCH]))


async def create_users(session: AsyncSession, count: int, *, prefix: str) -> list[uuid.UUID]:
    """``count`` active users with profiles (one shared, cached password hash)."""
    hashed = password_hash(DEFAULT_PASSWORD, SecuritySettings())
    ids = [uuid7() for _ in range(count)]
    await _insert(
        session,
        User,
        [
            {
                "id": user_id,
                "email": f"{prefix}-{user_id.hex}@example.org",
                "password_hash": hashed,
                "role": UserRole.USER,
                "status": UserStatus.ACTIVE,
            }
            for user_id in ids
        ],
    )
    await _insert(
        session,
        UserProfile,
        [{"user_id": user_id, "username": f"{prefix}_{user_id.hex[-16:]}"} for user_id in ids],
    )
    return ids


async def create_follows(
    session: AsyncSession, follower_ids: Sequence[uuid.UUID], followee_ids: Sequence[uuid.UUID]
) -> None:
    """Every follower follows every followee (accepted)."""
    now = datetime.now(UTC)
    await _insert(
        session,
        Follow,
        [
            {
                "follower_id": follower,
                "followee_id": followee,
                "status": FollowStatus.ACCEPTED,
                "accepted_at": now,
            }
            for follower in follower_ids
            for followee in followee_ids
        ],
    )


def celebrity_threshold(viewers: int) -> int:
    """``feed.celebrity_follower_threshold`` of a world with ``viewers`` viewers: above
    the followers of every followed author (the viewers) and reached by the
    celebrity alone (the viewers plus :data:`CELEBRITY_FANS`)."""
    return viewers + CELEBRITY_FANS


def grid_point(index: int) -> tuple[float, float]:
    """The ``index``-th map point of the grid (latitude, longitude)."""
    latitude = POINT_GRID_ORIGIN[0] + POINT_GRID_STEP * (index % POINT_GRID_WIDTH)
    longitude = POINT_GRID_ORIGIN[1] + POINT_GRID_STEP * (index // POINT_GRID_WIDTH)
    return latitude, longitude


async def create_public_points(
    session: AsyncSession,
    *,
    author_ids: Sequence[uuid.UUID],
    species_ids: Sequence[uuid.UUID],
    first_index: int,
    count: int,
) -> None:
    """``count`` verified public observations (exact public points) without posts,
    continuing the grid at ``first_index``."""
    geo = get_settings().geo
    now = datetime.now(UTC)
    media_rows: list[dict[str, Any]] = []
    observation_rows: list[dict[str, Any]] = []
    for offset in range(count):
        index = first_index + offset
        latitude, longitude = grid_point(index)
        location = generalize_location(
            latitude=latitude,
            longitude=longitude,
            altitude_m=None,
            requested=LocationVisibility.EXACT,
            is_sensitive=False,
            geo=geo,
        )
        assert location.public_latitude is not None
        assert location.public_longitude is not None
        author_id = author_ids[offset % len(author_ids)]
        media_id = uuid7()
        verified_at = now - timedelta(minutes=offset)
        media_rows.append(
            {
                "id": media_id,
                "owner_id": author_id,
                "purpose": MediaPurpose.OBSERVATION,
                "status": MediaStatus.PROCESSED,
                "bucket": Bucket.ORIGINALS.value,
                "object_key": f"ingested/observation/perf/{media_id}.jpg",
                "content_type": "image/jpeg",
                "byte_size": 1,
            }
        )
        observation_rows.append(
            {
                "id": uuid7(),
                "user_id": author_id,
                "media_id": media_id,
                "species_id": species_ids[offset % len(species_ids)],
                "status": ObservationStatus.VERIFIED,
                "raw_location": point_wkb(latitude, longitude),
                "location_source": LocationSource.DEVICE_GPS,
                "is_location_sensitive": False,
                "requested_location_visibility": LocationVisibility.EXACT,
                "location_visibility": location.location_visibility,
                "generalized_grid_id": location.grid_id,
                "grid_resolution": location.grid_resolution,
                "public_location": point_wkb(location.public_latitude, location.public_longitude),
                "observed_at": verified_at - timedelta(hours=1),
                "visibility": ContentVisibility.PUBLIC,
                "verification_method": VerificationMethod.AUTOMATIC,
                "verified_at": verified_at,
                "confidence_score": 0.9,
                "verification_attempts": 1,
            }
        )
    await _insert(session, MediaAsset, media_rows)
    await _insert(session, Observation, observation_rows)


def _photo_rows(
    author_id: uuid.UUID, post_id: uuid.UUID, created_at: datetime, count: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``count`` processed, attached post photos (private derivatives) and their links."""
    media_rows: list[dict[str, Any]] = []
    link_rows: list[dict[str, Any]] = []
    for position in range(count):
        media_id = uuid7()
        folder = f"derived/post/{created_at:%Y/%m}/{media_id}"
        media_rows.append(
            {
                "id": media_id,
                "owner_id": author_id,
                "purpose": MediaPurpose.POST,
                "status": MediaStatus.PROCESSED,
                "bucket": Bucket.ORIGINALS.value,
                "object_key": f"ingested/post/perf/{media_id}.jpg",
                "content_type": "image/jpeg",
                "byte_size": 1,
                "width": PHOTO_SIZE[0],
                "height": PHOTO_SIZE[1],
                "variants": {
                    "thumb_256": {
                        "bucket": Bucket.ORIGINALS.value,
                        "key": f"{folder}/thumb_256.webp",
                    },
                    "display_1280": {
                        "bucket": Bucket.ORIGINALS.value,
                        "key": f"{folder}/display_1280.webp",
                    },
                },
                "attached_at": created_at,
                "original_purged_at": created_at,
            }
        )
        link_rows.append({"post_id": post_id, "media_id": media_id, "position": position})
    return media_rows, link_rows


def _recent_post_row(
    author_id: uuid.UUID,
    kind: PostKind,
    body: str,
    visibility: ContentVisibility,
    *,
    created_at: datetime,
    likes: int,
) -> dict[str, Any]:
    return {
        "id": uuid7(),
        "author_id": author_id,
        "kind": kind,
        "body": body,
        "visibility": visibility,
        "status": ContentStatus.PUBLISHED,
        "like_count": likes,
        "created_at": created_at,
        "updated_at": created_at,
    }


async def create_photo_and_note_posts(
    session: AsyncSession,
    *,
    author_ids: Sequence[uuid.UUID],
    followed: frozenset[uuid.UUID],
    likers: Sequence[uuid.UUID],
    rng: random.Random,
) -> PhotoAndNotePosts:
    """:data:`PHOTO_POSTS_PER_AUTHOR` photo posts per author and :data:`NOTE_POSTS` public
    note posts round-robin, created at random moments of :data:`POST_SPAN`, each liked
    by :data:`LIKES_PER_POST` distinct ``likers``."""
    now = datetime.now(UTC)
    post_rows: list[dict[str, Any]] = []
    media_rows: list[dict[str, Any]] = []
    link_rows: list[dict[str, Any]] = []
    followers_only = 0
    for author_id in author_ids:
        for position in range(PHOTO_POSTS_PER_AUTHOR):
            visibility = ContentVisibility.PUBLIC
            if author_id in followed and position % 2 == 0:
                visibility = ContentVisibility.FOLLOWERS
                followers_only += 1
            row = _recent_post_row(
                author_id,
                PostKind.PHOTO,
                "Sabah ışığında çekildi.",
                visibility,
                created_at=now - POST_SPAN * rng.random(),
                likes=rng.randint(*LIKES_PER_POST),
            )
            post_rows.append(row)
            photos, links = _photo_rows(
                author_id, row["id"], row["created_at"], rng.randint(1, MAX_PHOTOS_PER_POST)
            )
            media_rows.extend(photos)
            link_rows.extend(links)
    post_rows.extend(
        _recent_post_row(
            author_ids[index % len(author_ids)],
            PostKind.NOTE,
            NOTE_BODIES[index % len(NOTE_BODIES)],
            ContentVisibility.PUBLIC,
            created_at=now - POST_SPAN * rng.random(),
            likes=rng.randint(*LIKES_PER_POST),
        )
        for index in range(NOTE_POSTS)
    )
    like_rows = [
        {"user_id": liker, "post_id": row["id"]}
        for row in post_rows
        for liker in rng.sample(list(likers), row["like_count"])
    ]
    await _insert(session, Post, post_rows)
    await _insert(session, MediaAsset, media_rows)
    await _insert(session, PostMedia, link_rows)
    await _insert(session, Like, like_rows)
    return PhotoAndNotePosts(
        photo_posts=len(author_ids) * PHOTO_POSTS_PER_AUTHOR,
        followers_only=followers_only,
        photos=len(media_rows),
        notes=NOTE_POSTS,
        likes=len(like_rows),
    )


def heatmap_cell_rows(
    species: Sequence[tuple[uuid.UUID, str]], rng: random.Random
) -> list[dict[str, Any]]:
    """400 distinct (resolution, cell, month) rows per species inside HEAT_AREA."""
    min_lon, min_lat, max_lon, max_lat = HEAT_AREA
    now = datetime.now(UTC)
    rows: list[dict[str, Any]] = []
    for species_id, category_code in species:
        for resolution, wanted in HEAT_ROWS_PER_RESOLUTION.items():
            keys: set[tuple[int, int]] = set()
            while len(keys) < wanted:
                cell = h3.latlng_to_cell(
                    rng.uniform(min_lat, max_lat), rng.uniform(min_lon, max_lon), resolution
                )
                keys.add((h3.str_to_int(cell), rng.randint(1, 12)))
            rows.extend(
                {
                    "resolution": resolution,
                    "h3_index": cell,
                    "species_id": species_id,
                    "month": month,
                    "category_code": category_code,
                    "is_sensitive": False,
                    "observation_count": rng.randint(1, 40),
                    "last_observed_at": now,
                }
                for cell, month in sorted(keys)
            )
    return rows


async def seed_world(session: AsyncSession, *, viewers: int) -> PerfWorld:
    """Seed the data set (module docstring) with ``viewers`` users following 150 authors."""
    rng = random.Random(SEED)
    species = [
        await create_species(
            session,
            category_code=CATEGORIES[index % len(CATEGORIES)],
            rarity_score=round(rng.random() * MAX_RARITY, 3),
            commit=False,
        )
        for index in range(SPECIES_COUNT)
    ]
    species_ids = [item.id for item in species]
    author_ids = await create_users(session, AUTHOR_COUNT, prefix="author")
    posts = await bulk_observation_posts(
        session,
        author_ids=author_ids,
        species_ids=species_ids,
        posts_per_author=POSTS_PER_AUTHOR,
        center=POINT_GRID_ORIGIN,
        grid_step_degrees=POINT_GRID_STEP,
        commit=False,
    )
    await create_public_points(
        session,
        author_ids=author_ids,
        species_ids=species_ids,
        first_index=len(posts),
        count=POINT_COUNT - len(posts),
    )
    heat_rows = heatmap_cell_rows([(item.id, item.category_code) for item in species], rng)
    await _insert(session, HeatmapCell, heat_rows)

    viewer_ids = await create_users(session, viewers, prefix="viewer")
    followed = author_ids[:FOLLOWED_AUTHORS]
    await create_follows(session, viewer_ids, followed)
    # The celebrity: CELEBRITY_FANS accepted followers besides the viewers.
    celebrity_id = followed[0]
    fans = await create_users(session, CELEBRITY_FANS, prefix="fan")
    await create_follows(session, fans, [celebrity_id])
    mix = await create_photo_and_note_posts(
        session, author_ids=author_ids, followed=frozenset(followed), likers=fans, rng=rng
    )
    await session.commit()
    # Fresh planner statistics for the seeded tables (as autovacuum would provide).
    await analyze(session)
    celebrities = await followed_celebrities(session, followed, viewers=viewers)
    assert celebrities == [celebrity_id], "exactly one followed author must be a celebrity"
    return PerfWorld(
        viewer_ids=viewer_ids,
        author_ids=author_ids,
        celebrity_id=celebrity_id,
        species_ids=species_ids,
        post_count=len(posts),
        point_count=POINT_COUNT,
        heatmap_rows=len(heat_rows),
        photo_posts=mix.photo_posts,
        followers_only_photo_posts=mix.followers_only,
        post_photos=mix.photos,
        note_posts=mix.notes,
    )


async def followed_celebrities(
    session: AsyncSession, followed: Sequence[uuid.UUID], *, viewers: int
) -> list[uuid.UUID]:
    """The followed authors with at least :func:`celebrity_threshold` accepted followers."""
    rows = await session.scalars(
        sa.select(Follow.followee_id)
        .where(Follow.followee_id.in_(followed), Follow.status == FollowStatus.ACCEPTED)
        .group_by(Follow.followee_id)
        .having(sa.func.count() >= celebrity_threshold(viewers))
    )
    return list(rows)


async def analyze(session: AsyncSession) -> None:
    """``ANALYZE`` the tables the seed fills (fresh planner statistics) and commit."""
    for table in ANALYZED_TABLES:
        await session.execute(sa.text(f"ANALYZE {table}"))
    await session.commit()


def bearer_headers(security: SecuritySettings, user_id: uuid.UUID) -> dict[str, str]:
    """A valid ``Authorization`` header for a seeded user (role user, token version 0)."""
    issued = AccessTokenCodec(security).issue(user_id=user_id, role=UserRole.USER, token_version=0)
    return {"Authorization": f"Bearer {issued.token}"}


def random_bboxes(
    rng: random.Random, area: tuple[float, float, float, float], zoom: int, count: int
) -> list[str]:
    """``count`` viewports of a phone screen at ``zoom`` (1.5 x 1.1 slippy tiles) whose
    centres lie inside ``area``."""
    min_lon, min_lat, max_lon, max_lat = area
    width = 360.0 / 2**zoom * 1.5
    height = width * 0.75
    boxes = []
    for _ in range(count):
        centre_lon = rng.uniform(min_lon, max_lon)
        centre_lat = rng.uniform(min_lat, max_lat)
        boxes.append(
            f"{centre_lon - width / 2:.5f},{max(centre_lat - height / 2, -85):.5f},"
            f"{centre_lon + width / 2:.5f},{min(centre_lat + height / 2, 85):.5f}"
        )
    return boxes
