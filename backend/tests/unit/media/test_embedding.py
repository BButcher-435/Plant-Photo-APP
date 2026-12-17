"""The default embedder: deterministic, normalised, orientation-aware."""

from __future__ import annotations

import math

import pytest
from PIL import Image

from app.modules.media.embedding import (
    GrayscaleThumbnailEmbedder,
    ImageEmbedder,
    cosine_similarity,
)
from app.modules.media.models import EMBEDDING_DIM, EMBEDDING_MODEL_VERSION
from app.modules.media.processing import decode_image
from tests.factories.media import encode, photo_exif, synthetic_picture

_EMBEDDER = GrayscaleThumbnailEmbedder()


def test_declares_the_stored_dimension_and_current_model_version() -> None:
    assert isinstance(_EMBEDDER, ImageEmbedder)
    assert _EMBEDDER.dimension == EMBEDDING_DIM == 512
    assert _EMBEDDER.model_version == EMBEDDING_MODEL_VERSION
    assert _EMBEDDER.model_name


def test_embedding_is_mean_centred_and_unit_length() -> None:
    vector = _EMBEDDER.embed(synthetic_picture(3))

    assert len(vector) == EMBEDDING_DIM
    assert math.isclose(sum(value * value for value in vector), 1.0, rel_tol=1e-9)
    assert abs(sum(vector)) < 1e-9


def test_embedding_is_deterministic() -> None:
    assert _EMBEDDER.embed(synthetic_picture(5)) == _EMBEDDER.embed(synthetic_picture(5))


def test_scaled_copy_is_nearly_identical_and_other_pictures_are_not() -> None:
    original = _EMBEDDER.embed(synthetic_picture(11))
    smaller = _EMBEDDER.embed(synthetic_picture(11).resize((320, 240)))
    other = _EMBEDDER.embed(synthetic_picture(12))

    assert cosine_similarity(original, smaller) > 0.99
    assert cosine_similarity(original, other) < 0.97


def test_uniform_image_maps_to_the_constant_unit_vector() -> None:
    vector = _EMBEDDER.embed(Image.new("RGB", (64, 64), (90, 90, 90)))

    assert vector == [1 / math.sqrt(EMBEDDING_DIM)] * EMBEDDING_DIM
    # Orthogonal to every mean-centred embedding.
    assert abs(cosine_similarity(vector, _EMBEDDER.embed(synthetic_picture(1)))) < 1e-9


def test_embedding_follows_the_exif_orientation() -> None:
    picture = synthetic_picture(21)
    # Stored sideways with an orientation tag that says "rotate 90 degrees clockwise".
    sideways = encode(
        picture.transpose(Image.Transpose.ROTATE_90), "PNG", exif=photo_exif(orientation=6)
    )

    upright, _ = decode_image(sideways, "image/png", max_pixels=50_000_000)

    assert upright.size == picture.size
    assert cosine_similarity(_EMBEDDER.embed(upright), _EMBEDDER.embed(picture)) > 0.999


def test_cosine_similarity_edge_cases() -> None:
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine_similarity([0.0, 0.0], [1.0, 1.0]) == 0.0
    assert math.isclose(cosine_similarity([1.0, 2.0], [2.0, 4.0]), 1.0)
    with pytest.raises(ValueError, match="dimension"):
        cosine_similarity([1.0], [1.0, 2.0])
