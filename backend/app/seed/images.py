"""Procedural nature photos for the seed (no network, no model, no stored assets).

:func:`nature_photo` draws a small landscape for a taxon category: a sky and
ground gradient from the category's palette, a seeded low-frequency light
texture and organic shapes (petals, crowns, ridges, stones, bodies, wings)
placed by a PRNG seeded with ``sha256(key)``. The texture dominates the
grey-level structure, so the photos of any two keys are distinct for the
duplicate check (pHash distance > 6, dHash distance > 8, grey-thumbnail
embedding cosine < 0.97; unit tested over the data set and random keys),
while the same key always gives the same bytes (no clock, fixed JPEG quality).

The JPEG carries camera EXIF: ``DateTimeOriginal`` (with its UTC offset),
the GPS position of the raw point and Make/Model ``Circuif Seed``. The media
pipeline must strip all of it from every derivative, so seeding exercises
the EXIF handling of observations, posts and direct messages alike.
"""

from __future__ import annotations

import hashlib
import io
import math
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Final

import numpy as np
from PIL import ExifTags, Image, ImageDraw, ImageFilter

__all__ = [
    "CATEGORY_CODES",
    "DEFAULT_SIZE",
    "JPEG_QUALITY",
    "SEED_CAMERA",
    "nature_photo",
]

DEFAULT_SIZE: Final = (1280, 960)
JPEG_QUALITY: Final = 88
SEED_CAMERA: Final = "Circuif Seed"
# The light texture: two octaves of smooth random fields (weights sum to 1) that
# scale the brightness between _SHADE_FLOOR and 1 (multiplicative, so nothing
# saturates). The fine grid matches the 9 x 8 sampling of the perceptual hashes.
_COARSE_WEIGHT: Final = 0.3
_FINE_WEIGHT: Final = 0.7
_COARSE_GRID: Final = (5, 4)
_FINE_GRID: Final = (10, 8)
_SHADE_FLOOR: Final = 0.35

RGB = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class _Palette:
    sky_top: RGB
    sky_horizon: RGB
    ground_near: RGB
    ground_far: RGB
    accents: tuple[RGB, ...]


_PALETTES: Final[Mapping[str, _Palette]] = MappingProxyType(
    {
        "flower": _Palette(
            (126, 178, 222),
            (214, 228, 236),
            (64, 118, 52),
            (118, 158, 78),
            ((214, 48, 62), (238, 196, 64), (182, 92, 196), (246, 246, 240)),
        ),
        "plant": _Palette(
            (138, 182, 214),
            (222, 230, 226),
            (92, 112, 58),
            (148, 160, 96),
            ((84, 132, 64), (122, 166, 88), (176, 148, 196), (58, 96, 52)),
        ),
        "tree": _Palette(
            (110, 160, 210),
            (200, 222, 232),
            (52, 86, 46),
            (96, 128, 72),
            ((34, 82, 46), (58, 112, 58), (96, 70, 44), (144, 168, 86)),
        ),
        "animal": _Palette(
            (150, 184, 210),
            (226, 222, 206),
            (138, 124, 86),
            (178, 164, 120),
            ((196, 112, 64), (242, 168, 176), (72, 60, 52), (224, 214, 196)),
        ),
        "insect": _Palette(
            (132, 186, 224),
            (230, 236, 222),
            (78, 134, 60),
            (132, 172, 90),
            ((206, 40, 36), (24, 24, 28), (238, 202, 60), (236, 236, 236)),
        ),
        "rock": _Palette(
            (148, 172, 196),
            (214, 214, 210),
            (124, 106, 88),
            (164, 150, 132),
            ((40, 40, 44), (226, 220, 204), (182, 140, 104), (112, 118, 126)),
        ),
        "mountain": _Palette(
            (96, 140, 196),
            (206, 220, 232),
            (94, 108, 74),
            (142, 150, 128),
            ((112, 116, 128), (236, 240, 244), (78, 88, 72), (152, 128, 106)),
        ),
    }
)
CATEGORY_CODES: Final = frozenset(_PALETTES)


def _rng(key: str) -> random.Random:
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    # Deterministic drawing, not security: the same key must give the same photo.
    return random.Random(int.from_bytes(digest[:16], "big"))  # noqa: S311


def _gradient(size: tuple[int, int], palette: _Palette, horizon: float) -> np.ndarray:
    """Sky above ``horizon`` (a fraction of the height), ground below; float32 RGB."""
    width, height = size
    rows = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    sky_t = np.clip(rows / horizon, 0.0, 1.0)
    ground_t = np.clip((rows - horizon) / (1.0 - horizon), 0.0, 1.0)
    sky = (1 - sky_t) * np.array(palette.sky_top) + sky_t * np.array(palette.sky_horizon)
    ground = (1 - ground_t) * np.array(palette.ground_far) + ground_t * np.array(
        palette.ground_near
    )
    column = np.where(rows < horizon, sky, ground).astype(np.float32)
    return np.repeat(column[:, None, :], width, axis=1)


def _texture(rng: random.Random, size: tuple[int, int], grid: tuple[int, int]) -> np.ndarray:
    """A smooth random field in [-1, 1] (a random grid enlarged bicubically)."""
    columns, rows = grid
    values = np.array(
        [rng.uniform(-1.0, 1.0) for _ in range(columns * rows)], dtype=np.float32
    ).reshape(rows, columns)
    field = Image.fromarray(values, mode="F").resize(size, Image.Resampling.BICUBIC)
    return np.clip(np.asarray(field, dtype=np.float32), -1.0, 1.0)


def _blob(
    draw: ImageDraw.ImageDraw,
    rng: random.Random,
    centre: tuple[float, float],
    radius: float,
    colour: RGB,
) -> None:
    """An irregular closed shape around ``centre`` (an organic outline)."""
    points = []
    lobes = rng.randint(5, 9)
    phase = rng.uniform(0, math.tau)
    for step in range(36):
        angle = math.tau * step / 36
        wobble = 1.0 + 0.28 * math.sin(lobes * angle + phase) + rng.uniform(-0.08, 0.08)
        points.append(
            (
                centre[0] + radius * wobble * math.cos(angle),
                centre[1] + radius * wobble * math.sin(angle),
            )
        )
    draw.polygon(points, fill=colour)


def _flowers(
    draw: ImageDraw.ImageDraw,
    rng: random.Random,
    size: tuple[int, int],
    palette: _Palette,
    horizon: float,
) -> None:
    width, height = size
    for _ in range(rng.randint(4, 9)):
        x, y = rng.uniform(0, width), rng.uniform(horizon * height, height)
        radius = rng.uniform(0.02, 0.06) * width
        petals = rng.randint(5, 8)
        colour = rng.choice(palette.accents[:3])
        draw.line([(x, y), (x + rng.uniform(-20, 20), height)], fill=palette.ground_near, width=6)
        for petal in range(petals):
            angle = math.tau * petal / petals
            px, py = x + radius * math.cos(angle), y + radius * math.sin(angle)
            draw.ellipse(
                [px - radius * 0.6, py - radius * 0.6, px + radius * 0.6, py + radius * 0.6],
                fill=colour,
            )
        draw.ellipse(
            [x - radius * 0.4, y - radius * 0.4, x + radius * 0.4, y + radius * 0.4],
            fill=palette.accents[1],
        )


def _plants(
    draw: ImageDraw.ImageDraw,
    rng: random.Random,
    size: tuple[int, int],
    palette: _Palette,
    horizon: float,
) -> None:
    width, height = size
    for _ in range(rng.randint(5, 10)):
        x, y = rng.uniform(0, width), rng.uniform(horizon * height, height)
        for _leaf in range(rng.randint(3, 6)):
            angle = rng.uniform(-math.pi * 0.9, -math.pi * 0.1)
            length = rng.uniform(0.04, 0.12) * width
            tip = (x + length * math.cos(angle), y + length * math.sin(angle))
            side = length * 0.18
            draw.polygon(
                [(x, y), (tip[0] - side, (y + tip[1]) / 2), tip, (tip[0] + side, (y + tip[1]) / 2)],
                fill=rng.choice(palette.accents),
            )


def _trees(
    draw: ImageDraw.ImageDraw,
    rng: random.Random,
    size: tuple[int, int],
    palette: _Palette,
    horizon: float,
) -> None:
    width, height = size
    for _ in range(rng.randint(3, 7)):
        x = rng.uniform(0, width)
        base = rng.uniform(horizon * height + 0.05 * height, height)
        tall = rng.uniform(0.2, 0.45) * height
        trunk = rng.uniform(0.01, 0.025) * width
        draw.rectangle([x - trunk, base - tall * 0.35, x + trunk, base], fill=palette.accents[2])
        if rng.random() < 0.5:
            spread = rng.uniform(0.05, 0.1) * width
            draw.polygon(
                [
                    (x - spread, base - tall * 0.3),
                    (x, base - tall),
                    (x + spread, base - tall * 0.3),
                ],
                fill=palette.accents[0],
            )
        else:
            _blob(
                draw,
                rng,
                (x, base - tall * 0.65),
                rng.uniform(0.05, 0.1) * width,
                palette.accents[1],
            )


def _animals(
    draw: ImageDraw.ImageDraw,
    rng: random.Random,
    size: tuple[int, int],
    palette: _Palette,
    horizon: float,
) -> None:
    width, height = size
    for _ in range(rng.randint(1, 4)):
        x, y = rng.uniform(0.1, 0.9) * width, rng.uniform(horizon, 0.9) * height
        body = rng.uniform(0.06, 0.14) * width
        colour = rng.choice(palette.accents[:2])
        draw.ellipse([x - body, y - body * 0.5, x + body, y + body * 0.5], fill=colour)
        head = body * 0.35
        hx = x + body * rng.choice((-1.0, 1.0))
        draw.ellipse(
            [hx - head, y - body * 0.8 - head, hx + head, y - body * 0.8 + head], fill=colour
        )
        draw.line([(hx, y - body * 0.8), (x, y)], fill=colour, width=max(4, int(head * 0.6)))


def _insects(
    draw: ImageDraw.ImageDraw,
    rng: random.Random,
    size: tuple[int, int],
    palette: _Palette,
    horizon: float,
) -> None:
    width, height = size
    _plants(draw, rng, size, palette, horizon)
    for _ in range(rng.randint(2, 5)):
        x, y = rng.uniform(0.1, 0.9) * width, rng.uniform(0.2, 0.9) * height
        radius = rng.uniform(0.02, 0.05) * width
        draw.ellipse(
            [x - radius, y - radius * 0.8, x + radius, y + radius * 0.8], fill=palette.accents[0]
        )
        for _dot in range(rng.randint(3, 7)):
            dx, dy = rng.uniform(-0.6, 0.6) * radius, rng.uniform(-0.5, 0.5) * radius
            dot = radius * 0.15
            draw.ellipse(
                [x + dx - dot, y + dy - dot, x + dx + dot, y + dy + dot], fill=palette.accents[1]
            )


def _rocks(
    draw: ImageDraw.ImageDraw,
    rng: random.Random,
    size: tuple[int, int],
    palette: _Palette,
    horizon: float,
) -> None:
    width, height = size
    for _ in range(rng.randint(3, 8)):
        x, y = rng.uniform(0, width), rng.uniform(horizon, 1.0) * height
        radius = rng.uniform(0.04, 0.12) * width
        corners = rng.randint(5, 8)
        points = [
            (
                x + radius * rng.uniform(0.6, 1.0) * math.cos(math.tau * c / corners),
                y + radius * 0.7 * rng.uniform(0.6, 1.0) * math.sin(math.tau * c / corners),
            )
            for c in range(corners)
        ]
        draw.polygon(points, fill=rng.choice(palette.accents))


def _mountains(
    draw: ImageDraw.ImageDraw,
    rng: random.Random,
    size: tuple[int, int],
    palette: _Palette,
    horizon: float,
) -> None:
    width, height = size
    for layer in range(rng.randint(2, 4)):
        base = horizon * height + layer * 0.04 * height
        points = [(0.0, float(height)), (0.0, base)]
        x = 0.0
        while x < width:
            x += rng.uniform(0.06, 0.18) * width
            points.append((min(x, float(width)), base - rng.uniform(0.05, 0.35) * height))
        points.extend([(float(width), base), (float(width), float(height))])
        draw.polygon(points, fill=palette.accents[layer % 2 * 2])
        peak = max(points[2:-2], key=lambda point: -point[1])
        snow = 0.03 * width
        draw.polygon(
            [(peak[0] - snow, peak[1] + snow), peak, (peak[0] + snow, peak[1] + snow)],
            fill=palette.accents[1],
        )


_Painter = Callable[[ImageDraw.ImageDraw, random.Random, tuple[int, int], _Palette, float], None]
_PAINTERS: Final[Mapping[str, _Painter]] = MappingProxyType(
    {
        "flower": _flowers,
        "plant": _plants,
        "tree": _trees,
        "animal": _animals,
        "insect": _insects,
        "rock": _rocks,
        "mountain": _mountains,
    }
)


def _dms(value: float) -> tuple[float, float, float]:
    degrees = int(abs(value))
    minutes_float = (abs(value) - degrees) * 60
    minutes = int(minutes_float)
    seconds = round((minutes_float - minutes) * 60, 4)
    return (float(degrees), float(minutes), seconds)


def _exif(gps: tuple[float, float] | None, captured_at: datetime | None) -> Image.Exif:
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = SEED_CAMERA
    exif[ExifTags.Base.Model] = SEED_CAMERA
    if captured_at is not None:
        details: dict[int, object] = {
            ExifTags.Base.DateTimeOriginal: captured_at.strftime("%Y:%m:%d %H:%M:%S")
        }
        offset = captured_at.utcoffset()
        if offset is not None:
            minutes = int(offset.total_seconds() // 60)
            sign = "-" if minutes < 0 else "+"
            details[ExifTags.Base.OffsetTimeOriginal] = (
                f"{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
            )
        exif[ExifTags.IFD.Exif] = details
    if gps is not None:
        latitude, longitude = gps
        exif[ExifTags.IFD.GPSInfo] = {
            ExifTags.GPS.GPSLatitudeRef: "N" if latitude >= 0 else "S",
            ExifTags.GPS.GPSLatitude: _dms(latitude),
            ExifTags.GPS.GPSLongitudeRef: "E" if longitude >= 0 else "W",
            ExifTags.GPS.GPSLongitude: _dms(longitude),
        }
    return exif


def nature_photo(
    key: str,
    *,
    category_code: str,
    size: tuple[int, int] = DEFAULT_SIZE,
    gps: tuple[float, float] | None = None,
    captured_at: datetime | None = None,
) -> bytes:
    """A JPEG landscape of ``category_code`` drawn deterministically from ``key``.

    ``gps`` is ``(latitude, longitude)`` and ``captured_at`` the moment the
    photo was "taken" (its UTC offset is written too); both go into the
    EXIF. Raises :class:`ValueError` for an unknown category or a size below
    16 pixels.
    """
    palette = _PALETTES.get(category_code)
    if palette is None:
        known = ", ".join(sorted(_PALETTES))
        msg = f"unknown category {category_code!r} (known: {known})"
        raise ValueError(msg)
    width, height = size
    if width < 16 or height < 16:
        msg = "the photo must be at least 16 x 16 pixels"
        raise ValueError(msg)
    rng = _rng(f"{category_code}:{key}")
    horizon = rng.uniform(0.32, 0.62)
    scene = Image.fromarray(np.clip(_gradient(size, palette, horizon), 0, 255).astype(np.uint8))
    _PAINTERS[category_code](ImageDraw.Draw(scene), rng, size, palette, horizon)
    # The light falls over the whole scene, shapes included, so no large shape
    # can flatten the texture that keeps the photos of different keys apart.
    field = _COARSE_WEIGHT * _texture(rng, size, _COARSE_GRID) + _FINE_WEIGHT * _texture(
        rng, size, _FINE_GRID
    )
    shade = _SHADE_FLOOR + (1.0 - _SHADE_FLOOR) * (field + 1.0) / 2.0
    tint = np.array([rng.uniform(0.85, 1.0) for _ in range(3)], dtype=np.float32)
    pixels = np.asarray(scene, dtype=np.float32) * tint * shade[:, :, None]
    picture = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), mode="RGB")
    picture = picture.filter(ImageFilter.GaussianBlur(radius=max(1.0, width / 640)))
    buffer = io.BytesIO()
    picture.save(buffer, "JPEG", quality=JPEG_QUALITY, exif=_exif(gps, captured_at))
    return buffer.getvalue()
