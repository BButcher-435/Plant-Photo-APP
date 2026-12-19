"""Procedural seed photos: deterministic, EXIF-bearing and never duplicates of each other.

Every photo the data set uploads (observations, posts, direct messages) and
200 random keys are pairwise distinct for the duplicate check (pHash
distance > 6, dHash distance > 8, grey-thumbnail embedding cosine < 0.97, the
default thresholds), except the deliberate copy (``photo_of``), which reuses
the original's arguments and so its exact bytes. The pairwise comparison
uses 480 x 360 renders (the perceptual hashes and the embedding work on
small thumbnails); one full-size render checks determinism and EXIF.
"""

from __future__ import annotations

import io
import itertools
import random
from datetime import datetime

import pytest
from PIL import ExifTags, Image

from app.core.config import Settings
from app.modules.media.dedup import compute_hashes, hamming
from app.modules.media.embedding import GrayscaleThumbnailEmbedder, cosine_similarity
from app.modules.media.processing import decode_image, extract_exif
from app.seed import data
from app.seed.data import TURKEY_TIME
from app.seed.images import CATEGORY_CODES, DEFAULT_SIZE, SEED_CAMERA, nature_photo

COMPARISON_SIZE = (480, 360)
RANDOM_KEYS = 200


def _data_set_photos() -> list[tuple[str, str]]:
    """``(key, category)`` of every distinct photo the seed uploads."""
    photos = [
        (item.key, data.species(item.species).category_code)
        for item in data.OBSERVATIONS
        if item.photo_of is None
    ]
    photos += [(photo.key, photo.category_code) for post in data.POSTS for photo in post.photos]
    photos += [
        (message.photo.key, message.photo.category_code)
        for conversation in data.CONVERSATIONS
        for message in conversation.messages
        if message.photo is not None
    ]
    return photos


def _signature(key: str, category: str) -> tuple[int, int, list[float]]:
    photo = nature_photo(key, category_code=category, size=COMPARISON_SIZE)
    image = Image.open(io.BytesIO(photo)).convert("RGB")
    hashes = compute_hashes(photo, image)
    return hashes.phash, hashes.dhash, GrayscaleThumbnailEmbedder().embed(image)


def test_photos_of_different_keys_are_never_duplicates() -> None:
    thresholds = Settings().verification
    rng = random.Random(20261217)
    categories = sorted(CATEGORY_CODES)
    keys = _data_set_photos()
    keys += [
        (f"random-{rng.getrandbits(64):x}", rng.choice(categories)) for _ in range(RANDOM_KEYS)
    ]
    assert len(set(keys)) == len(keys)
    signatures = [_signature(key, category) for key, category in keys]
    for (left, a), (right, b) in itertools.combinations(zip(keys, signatures, strict=True), 2):
        assert hamming(a[0], b[0]) > thresholds.duplicate_phash_max_distance, (left, right)
        assert hamming(a[1], b[1]) > thresholds.duplicate_dhash_max_distance, (left, right)
        similarity = cosine_similarity(a[2], b[2])
        assert similarity < thresholds.duplicate_embedding_min_similarity, (left, right)


def test_a_photo_is_deterministic_and_carries_camera_exif() -> None:
    item = data.observation("a_anemone")
    assert isinstance(item.observed, datetime)
    arguments = {
        "category_code": "flower",
        "gps": item.point,
        "captured_at": item.observed.astimezone(TURKEY_TIME),
    }
    photo = nature_photo(item.key, **arguments)  # type: ignore[arg-type]
    assert photo == nature_photo(item.key, **arguments)  # type: ignore[arg-type]
    assert photo != nature_photo("a_platanus", **arguments)  # type: ignore[arg-type]
    image = Image.open(io.BytesIO(photo))
    assert image.format == "JPEG"
    assert image.size == DEFAULT_SIZE
    exif = image.getexif()
    assert exif[ExifTags.Base.Make] == exif[ExifTags.Base.Model] == SEED_CAMERA
    _frame, raw_exif = decode_image(
        photo, "image/jpeg", max_pixels=Settings().media.max_image_pixels
    )
    summary = extract_exif(raw_exif)
    assert summary.fields is not None
    assert summary.fields["make"] == SEED_CAMERA
    gps = summary.fields["gps"]
    assert gps["latitude"] == pytest.approx(item.latitude, abs=1e-5)
    assert gps["longitude"] == pytest.approx(item.longitude, abs=1e-5)
    assert summary.captured_at == item.observed


def test_a_photo_without_gps_or_time_has_only_the_camera() -> None:
    exif = Image.open(io.BytesIO(nature_photo("plain", category_code="rock"))).getexif()
    assert exif[ExifTags.Base.Make] == SEED_CAMERA
    assert ExifTags.IFD.GPSInfo not in exif
    assert not exif.get_ifd(ExifTags.IFD.Exif)


def test_every_category_draws_and_unknown_ones_are_refused() -> None:
    for category in CATEGORY_CODES:
        assert nature_photo("k", category_code=category, size=(64, 48))[:2] == b"\xff\xd8"
    with pytest.raises(ValueError, match="unknown category"):
        nature_photo("k", category_code="volcano")
    with pytest.raises(ValueError, match="at least 16"):
        nature_photo("k", category_code="rock", size=(8, 8))
