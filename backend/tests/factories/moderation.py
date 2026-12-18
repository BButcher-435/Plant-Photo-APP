"""Content moderation for tests: settings with test doubles, subjects and decisions.

The doubles of :mod:`tests.moderation_doubles` are named by import path
(:data:`REJECT_ALL_TEXT`, ...). :func:`with_moderation` returns a copy of the
test settings whose ``moderation`` section lists them, so an app or a
pipeline built from it uses them (tests override the settings, not the
``get_moderation_pipeline`` dependency).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence

from PIL import Image

from app.core.config import Settings
from app.core.moderation import (
    ContentModerationPipeline,
    ContentSurface,
    ImageSubject,
    TextSubject,
    build_moderation_pipeline,
)

REJECT_ALL_TEXT = "tests.moderation_doubles:RejectAllText"
REVIEW_ALL_TEXT = "tests.moderation_doubles:ReviewAllText"
UNAVAILABLE_TEXT = "tests.moderation_doubles:UnavailableText"
REJECT_ALL_IMAGES = "tests.moderation_doubles:RejectAllImages"
REVIEW_ALL_IMAGES = "tests.moderation_doubles:ReviewAllImages"
UNAVAILABLE_IMAGES = "tests.moderation_doubles:UnavailableImages"


def with_moderation(
    settings: Settings,
    *,
    text_rules: Sequence[str] = (),
    image_rules: Sequence[str] = (),
    image_adapter: str = "none",
    mock_image_labels: Mapping[str, Mapping[str, float]] | None = None,
) -> Settings:
    """``settings`` with the given moderation rules and image adapter (validated)."""
    moderation = settings.moderation.model_validate(
        {
            **settings.moderation.model_dump(),
            "text_rules": list(text_rules),
            "image_rules": list(image_rules),
            "image_adapter": image_adapter,
            "mock_image_labels": {
                digest: dict(labels) for digest, labels in (mock_image_labels or {}).items()
            },
        }
    )
    return settings.model_copy(update={"moderation": moderation})


def moderation_pipeline(
    settings: Settings, *, text_rules: Sequence[str] = (), image_rules: Sequence[str] = ()
) -> ContentModerationPipeline:
    """A pipeline built from :func:`with_moderation`."""
    return build_moderation_pipeline(
        with_moderation(settings, text_rules=text_rules, image_rules=image_rules)
    )


def text_subject(
    text: str,
    *,
    surface: ContentSurface = ContentSurface.POST,
    author_id: uuid.UUID | None = None,
) -> TextSubject:
    return TextSubject(surface=surface, author_id=author_id, text=text)


def image_subject(
    *,
    surface: ContentSurface = ContentSurface.POST,
    author_id: uuid.UUID | None = None,
    sha256: str = "0" * 64,
    size: tuple[int, int] = (640, 480),
) -> ImageSubject:
    """A synthetic image subject (a plain RGB picture of ``size``)."""
    return ImageSubject(
        surface=surface,
        author_id=author_id or uuid.uuid4(),
        media_id=uuid.uuid4(),
        content_type="image/jpeg",
        width=size[0],
        height=size[1],
        sha256=sha256,
        phash=0,
        image=Image.new("RGB", size, (40, 120, 60)),
    )
