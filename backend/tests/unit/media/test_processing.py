"""Decoding, EXIF whitelist and derivatives of the media pipeline (pure functions)."""

from __future__ import annotations

import io
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pillow_heif
import pytest
from PIL import ExifTags, Image, ImageFile

from app.core.config import MediaSettings
from app.core.storage import IMAGE_CONTENT_TYPES
from app.modules.media.embedding import GrayscaleThumbnailEmbedder
from app.modules.media.enums import MediaPurpose
from app.modules.media.processing import (
    DERIVATIVE_METHOD,
    FORMAT_BY_CONTENT_TYPE,
    REQUEST_DERIVATIVE_METHOD,
    TOO_MANY_PIXELS,
    UNDECODABLE_IMAGE,
    UNSUPPORTED_FORMAT,
    ImageRejected,
    ProcessedMedia,
    analyse_image,
    decode_image,
    derivative_method,
    encode_derivative,
    extract_exif,
)
from app.modules.media.service import DISPLAY_VARIANT, THUMBNAIL_VARIANT
from app.modules.observations.enums import RejectionReason
from tests.factories.media import (
    CONTENT_TYPE_BY_FORMAT,
    ImageFormat,
    encode,
    image_bytes,
    photo_exif,
    synthetic_picture,
)

_MAX_PIXELS = 50_000_000
_FORMATS: tuple[ImageFormat, ...] = ("JPEG", "PNG", "WEBP", "HEIF")
_POINT = (38.6123, 27.4321, 512.5)


@pytest.fixture(autouse=True)
def _restore_pillow_pixel_limit() -> Iterator[None]:
    # decode_image sets Image.MAX_IMAGE_PIXELS from the settings it is given.
    previous = Image.MAX_IMAGE_PIXELS
    yield
    Image.MAX_IMAGE_PIXELS = previous


def _exif_of(data: bytes) -> Image.Exif:
    with Image.open(io.BytesIO(data)) as opened:
        return opened.getexif()


def _rejection(data: bytes, content_type: str, *, max_pixels: int = _MAX_PIXELS) -> ImageRejected:
    with pytest.raises(ImageRejected) as caught:
        decode_image(data, content_type, max_pixels=max_pixels)
    assert caught.value.reason is RejectionReason.LOW_QUALITY
    return caught.value


# --- Formats --------------------------------------------------------------------


def test_every_accepted_upload_type_has_a_decoder() -> None:
    assert set(IMAGE_CONTENT_TYPES) <= set(FORMAT_BY_CONTENT_TYPE)
    assert FORMAT_BY_CONTENT_TYPE["image/heif"] == "HEIF"


@pytest.mark.parametrize("fmt", _FORMATS)
def test_decodes_every_accepted_format(fmt: ImageFormat) -> None:
    image, _ = decode_image(
        image_bytes(4, fmt=fmt), CONTENT_TYPE_BY_FORMAT[fmt], max_pixels=_MAX_PIXELS
    )

    assert image.mode == "RGB"
    assert image.size == (640, 480)
    assert image.info == {}


def test_heic_upload_is_decoded_like_an_iphone_photo() -> None:
    data = image_bytes(9, fmt="HEIF", gps=_POINT)
    assert data[4:12] == b"ftypheic"
    assert pillow_heif.is_supported(data)

    image, exif = decode_image(data, "image/heic", max_pixels=_MAX_PIXELS)

    assert image.size == (640, 480)
    summary = extract_exif(exif)
    assert summary.fields is not None
    assert summary.fields["gps"]["latitude"] == pytest.approx(_POINT[0], abs=1e-6)


def test_content_type_parameters_and_case_are_ignored() -> None:
    image, _ = decode_image(image_bytes(1), "Image/JPEG; charset=binary", max_pixels=_MAX_PIXELS)

    assert image.size == (640, 480)


def test_png_uploaded_as_jpeg_is_rejected() -> None:
    rejection = _rejection(image_bytes(1, fmt="PNG"), "image/jpeg")

    assert rejection.explanation == UNSUPPORTED_FORMAT


@pytest.mark.parametrize("content_type", ["image/gif", "image/svg+xml", "application/pdf", ""])
def test_unsupported_content_types_are_rejected(content_type: str) -> None:
    assert _rejection(image_bytes(1), content_type).explanation == UNSUPPORTED_FORMAT


def test_garbage_is_rejected() -> None:
    assert _rejection(b"not an image at all", "image/jpeg").explanation == UNSUPPORTED_FORMAT


def test_truncated_image_is_rejected_as_undecodable() -> None:
    data = image_bytes(2, fmt="PNG")

    rejection = _rejection(data[: len(data) // 2], "image/png")

    assert rejection.explanation == UNDECODABLE_IMAGE


def test_decompression_bomb_is_rejected_without_decoding(monkeypatch: pytest.MonkeyPatch) -> None:
    limit = 1_000_000
    buffer = io.BytesIO()
    # 1.5 x the limit: tiny on disk, 1.5 megapixels once decoded.
    Image.new("L", (1500, 1000), 128).save(buffer, "PNG")
    data = buffer.getvalue()
    assert len(data) < 10_000

    def refuse_to_decode(self: ImageFile.ImageFile) -> None:
        raise AssertionError("pixel data must not be decoded")

    monkeypatch.setattr(ImageFile.ImageFile, "load", refuse_to_decode)

    rejection = _rejection(data, "image/png", max_pixels=limit)

    assert rejection.explanation == TOO_MANY_PIXELS


def test_pixel_limit_is_checked_even_when_pillow_would_allow_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Whatever Pillow's own guard says, the configured limit decides.
    original_open = Image.open

    def open_without_guard(*args: object, **kwargs: object) -> Image.Image:
        Image.MAX_IMAGE_PIXELS = None  # disables Pillow's decompression-bomb check
        return original_open(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Image, "open", open_without_guard)
    data = image_bytes(1, size=(1200, 1000), fmt="PNG")

    rejection = _rejection(data, "image/png", max_pixels=1_000_000)

    assert rejection.explanation == TOO_MANY_PIXELS


def test_multi_frame_images_use_frame_zero() -> None:
    frames = [Image.new("RGB", (40, 30), colour) for colour in ((250, 0, 0), (0, 250, 0))]
    buffer = io.BytesIO()
    frames[0].save(buffer, "WEBP", save_all=True, append_images=frames[1:], lossless=True)

    image, _ = decode_image(buffer.getvalue(), "image/webp", max_pixels=_MAX_PIXELS)

    red, green, _blue = image.getpixel((5, 5))  # type: ignore[misc]
    assert red > 200
    assert green < 50


def test_transparency_is_composited_over_white() -> None:
    buffer = io.BytesIO()
    Image.new("RGBA", (20, 20), (0, 0, 0, 0)).save(buffer, "PNG")

    image, _ = decode_image(buffer.getvalue(), "image/png", max_pixels=_MAX_PIXELS)

    assert image.getpixel((10, 10)) == (255, 255, 255)


@pytest.mark.parametrize(
    ("orientation", "expected_size"),
    [(1, (64, 32)), (3, (64, 32)), (6, (32, 64)), (8, (32, 64))],
)
def test_exif_orientation_is_applied(orientation: int, expected_size: tuple[int, int]) -> None:
    data = encode(
        synthetic_picture(1, size=(64, 32)), "PNG", exif=photo_exif(orientation=orientation)
    )

    image, _ = decode_image(data, "image/png", max_pixels=_MAX_PIXELS)

    assert image.size == expected_size


# --- EXIF -----------------------------------------------------------------------


def test_exif_whitelist_keeps_only_the_listed_fields() -> None:
    exif = photo_exif(
        gps=_POINT,
        extra={ExifTags.Base.Artist: "Ayse Yilmaz", ExifTags.Base.Copyright: "private"},
    )

    summary = extract_exif(_exif_of(image_bytes(3, exif=exif)))

    assert summary.fields is not None
    assert set(summary.fields) == {
        "make",
        "model",
        "lens_model",
        "date_time_original",
        "offset_time_original",
        "gps",
    }
    assert summary.fields["make"] == "Circuif"
    assert summary.fields["model"] == "Field Camera 2"
    assert summary.fields["lens_model"] == "Macro 60mm"
    assert summary.fields["date_time_original"] == "2026-04-12T10:31:00"
    assert summary.fields["offset_time_original"] == "+03:00"
    gps = summary.fields["gps"]
    assert gps["latitude"] == pytest.approx(_POINT[0], abs=1e-6)
    assert gps["longitude"] == pytest.approx(_POINT[1], abs=1e-6)
    assert gps["altitude_m"] == pytest.approx(_POINT[2])
    flattened = repr(summary.fields)
    assert "SN-0042-SECRET" not in flattened
    assert "Ayse" not in flattened
    assert "private" not in flattened


def test_capture_time_needs_the_utc_offset() -> None:
    with_offset = extract_exif(_exif_of(image_bytes(3, exif=photo_exif())))
    assert with_offset.captured_at == datetime(2026, 4, 12, 7, 31, tzinfo=UTC)
    assert with_offset.captured_at is not None
    assert with_offset.captured_at.utcoffset() == timedelta(hours=3)

    negative = extract_exif(
        _exif_of(image_bytes(3, exif=photo_exif(offset_time_original="-05:30")))
    )
    assert negative.captured_at is not None
    assert negative.captured_at.tzinfo == timezone(-timedelta(hours=5, minutes=30))

    without = extract_exif(_exif_of(image_bytes(3, exif=photo_exif(offset_time_original=None))))
    assert without.captured_at is None
    assert without.fields is not None
    assert without.fields["date_time_original"] == "2026-04-12T10:31:00"
    assert "offset_time_original" not in without.fields


@pytest.mark.parametrize("value", ["not a date", "0000:00:00 00:00:00", ""])
def test_unparseable_capture_times_are_dropped(value: str) -> None:
    summary = extract_exif(_exif_of(image_bytes(3, exif=photo_exif(date_time_original=value))))

    assert summary.captured_at is None
    assert summary.fields is not None
    assert "date_time_original" not in summary.fields


@pytest.mark.parametrize("offset", ["+3", "+99:00", "Z", "+03:00:00"])
def test_invalid_offsets_are_dropped(offset: str) -> None:
    summary = extract_exif(_exif_of(image_bytes(3, exif=photo_exif(offset_time_original=offset))))

    assert summary.captured_at is None
    assert summary.fields is not None
    assert "offset_time_original" not in summary.fields


def test_southern_western_and_below_sea_level_coordinates_are_signed() -> None:
    summary = extract_exif(_exif_of(image_bytes(3, gps=(-33.9, -70.65, -12.0))))

    assert summary.fields is not None
    gps = summary.fields["gps"]
    assert gps["latitude"] == pytest.approx(-33.9, abs=1e-6)
    assert gps["longitude"] == pytest.approx(-70.65, abs=1e-6)
    assert gps["altitude_m"] == pytest.approx(-12.0)


def test_gps_without_altitude_and_invalid_gps() -> None:
    plain = extract_exif(_exif_of(image_bytes(3, gps=(41.0, 29.0))))
    assert plain.fields is not None
    assert set(plain.fields["gps"]) == {"latitude", "longitude"}

    exif = photo_exif()
    exif[ExifTags.IFD.GPSInfo] = {
        ExifTags.GPS.GPSLatitudeRef: "N",
        ExifTags.GPS.GPSLatitude: (95.0, 0.0, 0.0),
        ExifTags.GPS.GPSLongitudeRef: "E",
        ExifTags.GPS.GPSLongitude: (27.0, 0.0, 0.0),
    }
    out_of_range = extract_exif(_exif_of(image_bytes(3, exif=exif)))
    assert out_of_range.fields is not None
    assert "gps" not in out_of_range.fields


def test_no_exif_gives_no_fields() -> None:
    summary = extract_exif(_exif_of(image_bytes(3)))

    assert summary.fields is None
    assert summary.captured_at is None


def test_text_values_are_cleaned_and_bounded() -> None:
    exif = photo_exif(make="  Acme\x00\x07 ", model="M" * 300, lens_model="   ")

    summary = extract_exif(_exif_of(image_bytes(3, exif=exif)))

    assert summary.fields is not None
    assert summary.fields["make"] == "Acme"
    assert summary.fields["model"] == "M" * 64
    assert "lens_model" not in summary.fields


# --- Derivatives and analysis ---------------------------------------------------


def _assert_metadata_free_webp(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as derivative:
        derivative.load()
        assert derivative.format == "WEBP"
        assert len(derivative.getexif()) == 0
        assert "exif" not in derivative.info
        assert "xmp" not in derivative.info
        assert "icc_profile" not in derivative.info
        return derivative.copy()


@pytest.mark.parametrize("fmt", _FORMATS)
def test_derivatives_carry_no_metadata(fmt: ImageFormat) -> None:
    data = image_bytes(5, fmt=fmt, gps=_POINT)
    assert len(_exif_of(data)) > 0

    analysis = analyse_image(
        data,
        CONTENT_TYPE_BY_FORMAT[fmt],
        media=MediaSettings(),
        embedder=GrayscaleThumbnailEmbedder(),
    )

    thumb = _assert_metadata_free_webp(analysis.derivatives[THUMBNAIL_VARIANT])
    display = _assert_metadata_free_webp(analysis.derivatives[DISPLAY_VARIANT])
    assert max(thumb.size) == 256
    assert display.size == (640, 480)  # never upscaled


def test_derivative_sizes_follow_the_settings() -> None:
    picture = synthetic_picture(1, size=(2000, 1000))

    assert Image.open(io.BytesIO(encode_derivative(picture, 300))).size == (300, 150)
    assert Image.open(io.BytesIO(encode_derivative(picture, 1280))).size == (1280, 640)


@pytest.mark.parametrize("purpose", list(MediaPurpose))
def test_photos_processed_in_their_request_use_the_faster_encoder_effort(
    purpose: MediaPurpose,
) -> None:
    in_request = purpose in {MediaPurpose.POST, MediaPurpose.MESSAGE, MediaPurpose.AVATAR}
    assert derivative_method(purpose) == (
        REQUEST_DERIVATIVE_METHOD if in_request else DERIVATIVE_METHOD
    )


def test_the_encoder_effort_keeps_size_and_metadata_free_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = image_bytes(9, gps=_POINT)
    efforts: list[object] = []
    save = Image.Image.save

    def recording_save(self: Image.Image, fp: Any, *args: Any, **kwargs: Any) -> None:
        efforts.append(kwargs.get("method"))
        save(self, fp, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "save", recording_save)

    fast = analyse_image(
        data,
        "image/jpeg",
        media=MediaSettings(),
        embedder=GrayscaleThumbnailEmbedder(),
        method=REQUEST_DERIVATIVE_METHOD,
    )
    default = analyse_image(
        data, "image/jpeg", media=MediaSettings(), embedder=GrayscaleThumbnailEmbedder()
    )

    assert efforts == [REQUEST_DERIVATIVE_METHOD] * 2 + [DERIVATIVE_METHOD] * 2
    for analysis in (fast, default):
        assert _assert_metadata_free_webp(analysis.derivatives[DISPLAY_VARIANT]).size == (
            640,
            480,
        )
    # Same pixels and hashes: only the encoder's effort differs.
    assert fast.hashes == default.hashes


def test_analysis_combines_hashes_exif_and_embedding() -> None:
    data = image_bytes(8, gps=_POINT)

    analysis = analyse_image(
        data, "image/jpeg", media=MediaSettings(), embedder=GrayscaleThumbnailEmbedder()
    )

    assert (analysis.width, analysis.height) == (640, 480)
    assert len(analysis.embedding) == 512
    assert analysis.exif.fields is not None
    assert "gps" in analysis.exif.fields
    # Large values stay out of logs and tracebacks.
    text = repr(analysis)
    assert "embedding" not in text
    assert "38.61" not in text


def test_an_embedder_returning_a_bad_vector_is_refused() -> None:
    class Broken(GrayscaleThumbnailEmbedder):
        def embed(self, image: Image.Image) -> list[float]:
            return [float("nan")] * 512

    with pytest.raises(ValueError, match="invalid vector"):
        analyse_image(image_bytes(1), "image/jpeg", media=MediaSettings(), embedder=Broken())


def test_processed_media_repr_hides_image_and_embedding() -> None:
    processed = ProcessedMedia(
        media_id=uuid.uuid4(),
        purpose=MediaPurpose.OBSERVATION,
        content_type="image/jpeg",
        sha256="0" * 64,
        phash=1,
        dhash=2,
        width=640,
        height=480,
        embedding=(0.123456789,) * 512,
        embedding_model_version="v1",
        image=synthetic_picture(1),
        variants={},
        meets_min_size=True,
    )

    text = repr(processed)
    assert "0.123456789" not in text
    assert "Image" not in text
