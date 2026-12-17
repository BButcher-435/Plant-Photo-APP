"""The upload allowlist only accepts formats the image stack can decode.

Derivative generation, EXIF stripping and perceptual hashing all open the
original with Pillow. HEIC (the iPhone camera default) needs pillow-heif's
opener, which the media pipeline registers at start-up with
``pillow_heif.register_heif_opener()``.
"""

from __future__ import annotations

import io

import imagehash
import pillow_heif
import pytest
from PIL import Image

from app.core.storage import IMAGE_CONTENT_TYPES

# Pillow format names used to produce a sample of each accepted media type.
_ENCODERS = {
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
    "image/heic": "HEIF",
}
_COLOUR = (34, 139, 34)


@pytest.fixture(scope="module", autouse=True)
def _heif_opener() -> None:
    pillow_heif.register_heif_opener()


def _sample(pillow_format: str) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (32, 24), _COLOUR).save(buffer, format=pillow_format, quality=95)
    return buffer.getvalue()


def test_every_accepted_content_type_has_a_sample_encoder() -> None:
    assert set(_ENCODERS) == set(IMAGE_CONTENT_TYPES)


@pytest.mark.parametrize("content_type", sorted(IMAGE_CONTENT_TYPES))
def test_accepted_uploads_can_be_decoded(content_type: str) -> None:
    data = _sample(_ENCODERS[content_type])

    with Image.open(io.BytesIO(data)) as image:
        image.load()
        assert image.size == (32, 24)
        assert image.format == _ENCODERS[content_type]
        pixel = image.convert("RGB").getpixel((16, 12))
        assert isinstance(pixel, tuple)
        assert sum(abs(got - want) for got, want in zip(pixel, _COLOUR, strict=True)) < 30
        assert imagehash.phash(image) is not None


def test_heic_sample_is_a_real_heic_container() -> None:
    data = _sample("HEIF")

    # ISO BMFF "ftyp" box with the HEIC brand: what iPhones upload.
    assert data[4:12] == b"ftypheic"
    assert pillow_heif.is_supported(data)
