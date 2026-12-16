"""Builders for verification unit tests: synthetic images, media facts, contexts, briefs.

Images are generated in memory and deterministic by seed, so every test sees
the same pixels on every run.
"""

from __future__ import annotations

import hashlib
import random
import uuid
from datetime import UTC, datetime
from typing import Any, cast

from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import VerificationSettings
from app.core.enums import LocationVisibility
from app.modules.observations.enums import StepOutcome, VerificationStep
from app.modules.observations.geo import latlng_to_cell
from app.modules.observations.verification.rules import (
    MediaFacts,
    OnError,
    RuleContext,
    RuleResult,
)
from app.modules.species.service import SpeciesBrief

# A point on Spil Dagi (Manisa). Its res-6 cell centre and the vertices of
# that cell are all farther than 0.0005 degrees from it in latitude and in
# longitude (checked by the tests that rely on it).
RAW_LATITUDE = 38.5612345
RAW_LONGITUDE = 27.4401234
RAW_CELL_RESOLUTION = 7
RAW_CELL = latlng_to_cell(RAW_LATITUDE, RAW_LONGITUDE, RAW_CELL_RESOLUTION)


def noise_image(width: int = 640, height: int = 480, *, seed: int = 1) -> Image.Image:
    """An RGB image of uniformly random pixels (high contrast everywhere)."""
    data = random.Random(seed).randbytes(width * height * 3)
    return Image.frombytes("RGB", (width, height), data)


def uniform_image(
    width: int = 640, height: int = 480, color: tuple[int, int, int] = (96, 120, 88)
) -> Image.Image:
    """A single-colour RGB image."""
    return Image.new("RGB", (width, height), color)


def noisy_uniform_image(
    width: int = 640,
    height: int = 480,
    *,
    level: int = 100,
    amplitude: int = 12,
    seed: int = 2,
) -> Image.Image:
    """A grey frame with independent per-pixel sensor noise of +/- ``amplitude``."""
    rng = random.Random(seed)
    values = bytes(
        max(0, min(255, level + rng.randint(-amplitude, amplitude))) for _ in range(width * height)
    )
    return Image.frombytes("L", (width, height), values).convert("RGB")


def two_tone_image(width: int = 640, height: int = 480) -> Image.Image:
    """Left half black, right half white (grayscale stddev 127.5)."""
    image = Image.new("RGB", (width, height), (0, 0, 0))
    image.paste((255, 255, 255), (width // 2, 0, width, height))
    return image


def media_facts(image: Image.Image | None = None, **overrides: Any) -> MediaFacts:
    """Consistent facts for ``image`` (a noise image by default)."""
    picture = image if image is not None else noise_image()
    values: dict[str, Any] = {
        "media_id": uuid.uuid4(),
        "content_type": "image/jpeg",
        "sha256": hashlib.sha256(picture.tobytes()).hexdigest(),
        "phash": -0x1234_5678_9ABC_DEF0,
        "dhash": 0x0FED_CBA9_8765_4321,
        "width": picture.width,
        "height": picture.height,
        "embedding": (0.6, 0.8),
        "image": picture,
    }
    values.update(overrides)
    return MediaFacts(**values)


def species_brief(**overrides: Any) -> SpeciesBrief:
    """An Anemone coronaria brief (location sensitive, with a GBIF key)."""
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "scientific_name": "Anemone coronaria",
        "common_name_tr": "Anemon lalesi",
        "common_name_en": "Poppy anemone",
        "category_code": "flower",
        "is_endemic": True,
        "is_protected": False,
        "iucn_status": None,
        "is_location_sensitive": True,
        "rarity_score": 0.4,
        "active_months": (2, 3, 4, 5),
        "external_refs": {"gbif_key": 3033830},
        "has_habitat_range": True,
        "is_active": True,
    }
    values.update(overrides)
    return SpeciesBrief(**values)


def rule_context(settings: VerificationSettings, **overrides: Any) -> RuleContext:
    """A first-attempt context at :data:`RAW_LATITUDE`/:data:`RAW_LONGITUDE`."""
    values: dict[str, Any] = {
        "observation_id": uuid.uuid4(),
        "user_id": uuid.uuid4(),
        "attempt": 1,
        "category_code": "flower",
        "suggested_species_id": uuid.uuid4(),
        "observed_at": datetime(2026, 4, 12, 9, 30, tzinfo=UTC),
        "latitude": RAW_LATITUDE,
        "longitude": RAW_LONGITUDE,
        "location_cell": RAW_CELL,
        "location_visibility": LocationVisibility.GENERALIZED,
        "is_sensitive_snapshot": True,
        "media": media_facts(),
        "settings": settings,
    }
    values.update(overrides)
    return RuleContext(**values)


class StubRule:
    """A minimal valid rule; attributes are adjustable per test."""

    def __init__(
        self,
        name: str,
        *,
        version: str = "1",
        step: Any = VerificationStep.HABITAT_MATCH,
        on_error: Any = OnError.RETRY,
    ) -> None:
        self.name = name
        self.version = version
        self.step = step
        self.on_error = on_error

    async def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:
        return RuleResult(outcome=StepOutcome.PASSED, score=1.0, explanation=self.name)


class UnusedSession:
    """A session stand-in that fails loudly if a rule touches the database."""

    def __getattr__(self, name: str) -> Any:
        msg = f"the database was used ({name})"
        raise AssertionError(msg)


def unused_session() -> AsyncSession:
    return cast(AsyncSession, UnusedSession())
