"""The media factory's guarantees that duplicate tests rely on (contract 15.10)."""

from __future__ import annotations

import itertools

import pytest

from app.core.config import MediaSettings, VerificationSettings
from app.modules.media.dedup import hamming
from app.modules.media.embedding import GrayscaleThumbnailEmbedder, cosine_similarity
from app.modules.media.processing import ImageAnalysis, analyse_image
from tests.factories.media import (
    CONTENT_TYPE_BY_FORMAT,
    ImageFormat,
    image_bytes,
    reencoded,
)

_SEEDS = range(50)
_THRESHOLDS = VerificationSettings()


def _analyse(data: bytes, fmt: ImageFormat = "JPEG") -> ImageAnalysis:
    return analyse_image(
        data,
        CONTENT_TYPE_BY_FORMAT[fmt],
        media=MediaSettings(),
        embedder=GrayscaleThumbnailEmbedder(),
    )


@pytest.fixture(scope="module")
def analyses() -> list[ImageAnalysis]:
    return [_analyse(image_bytes(seed)) for seed in _SEEDS]


def test_images_of_different_seeds_are_never_duplicates(analyses: list[ImageAnalysis]) -> None:
    for first, second in itertools.combinations(analyses, 2):
        assert first.hashes.sha256 != second.hashes.sha256
        assert hamming(first.hashes.phash, second.hashes.phash) > (
            _THRESHOLDS.duplicate_phash_max_distance
        )
        assert hamming(first.hashes.dhash, second.hashes.dhash) > (
            _THRESHOLDS.duplicate_dhash_max_distance
        )
        assert cosine_similarity(first.embedding, second.embedding) < (
            _THRESHOLDS.duplicate_embedding_min_similarity
        )


def test_images_are_deterministic_by_seed() -> None:
    assert image_bytes(3) == image_bytes(3)
    assert image_bytes(3, fmt="PNG") == image_bytes(3, fmt="PNG")
    assert image_bytes(3) != image_bytes(4)


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP", "HEIF"])
def test_reencoded_images_are_near_duplicates(
    analyses: list[ImageAnalysis], fmt: ImageFormat
) -> None:
    for seed in range(5):
        original = analyses[seed]
        copy = _analyse(reencoded(seed, fmt), fmt)

        assert copy.hashes.sha256 != original.hashes.sha256
        assert hamming(copy.hashes.phash, original.hashes.phash) <= (
            _THRESHOLDS.duplicate_phash_max_distance
        )
        assert hamming(copy.hashes.dhash, original.hashes.dhash) <= (
            _THRESHOLDS.duplicate_dhash_max_distance
        )
        assert cosine_similarity(copy.embedding, original.embedding) >= (
            _THRESHOLDS.duplicate_embedding_min_similarity
        )


def test_images_pass_the_minimum_size_rule() -> None:
    analysis = _analyse(image_bytes(1))

    assert min(analysis.width, analysis.height) >= MediaSettings().min_image_side_px
