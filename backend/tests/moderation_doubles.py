"""Content moderation test doubles, loadable by import path.

Configure them like any plugin, e.g.
``ModerationSettings(text_rules=["tests.moderation_doubles:RejectAllText"])``:
every Phase 4 surface then exercises each verdict before (and besides) the
built-in rules. Each double checks every :class:`ContentSurface` and records
the subjects it saw (class attribute ``seen``, cleared with :func:`reset`).
"""

from __future__ import annotations

from typing import ClassVar

from app.core.moderation import (
    ContentSurface,
    ImageSubject,
    ModerationCategory,
    ModerationUnavailableError,
    ModerationVerdict,
    RuleFinding,
    RuleKind,
    TextSubject,
)

__all__ = [
    "RejectAllImages",
    "RejectAllText",
    "ReviewAllImages",
    "ReviewAllText",
    "UnavailableImages",
    "UnavailableText",
    "reset",
]

ALL_SURFACES: frozenset[ContentSurface] = frozenset(ContentSurface)
UNAVAILABLE_MESSAGE = "test moderation service unreachable"


def _finding(rule: str, verdict: ModerationVerdict) -> RuleFinding:
    return RuleFinding(
        rule=rule,
        version="1",
        verdict=verdict,
        code=f"{rule}_hit",
        category=ModerationCategory.ABUSE,
        details={},
    )


class _TextDouble:
    name: ClassVar[str]
    version: ClassVar[str] = "1"
    surfaces: ClassVar[frozenset[ContentSurface]] = ALL_SURFACES
    kind: ClassVar[RuleKind] = "text"
    seen: ClassVar[list[TextSubject]]


class _ImageDouble:
    name: ClassVar[str]
    version: ClassVar[str] = "1"
    surfaces: ClassVar[frozenset[ContentSurface]] = ALL_SURFACES
    kind: ClassVar[RuleKind] = "image"
    seen: ClassVar[list[ImageSubject]]


class RejectAllText(_TextDouble):
    """Rejects every text (code ``reject_all_text_hit``)."""

    name = "reject_all_text"
    seen: ClassVar[list[TextSubject]] = []

    async def check(self, subject: TextSubject) -> RuleFinding | None:
        type(self).seen.append(subject)
        return _finding(self.name, ModerationVerdict.REJECT)


class ReviewAllText(_TextDouble):
    """Holds every text for review (code ``review_all_text_hit``)."""

    name = "review_all_text"
    seen: ClassVar[list[TextSubject]] = []

    async def check(self, subject: TextSubject) -> RuleFinding | None:
        type(self).seen.append(subject)
        return _finding(self.name, ModerationVerdict.REVIEW)


class UnavailableText(_TextDouble):
    """Raises :class:`ModerationUnavailableError` for every text."""

    name = "unavailable_text"
    seen: ClassVar[list[TextSubject]] = []

    async def check(self, subject: TextSubject) -> RuleFinding | None:
        type(self).seen.append(subject)
        raise ModerationUnavailableError(UNAVAILABLE_MESSAGE, status_code=503)


class RejectAllImages(_ImageDouble):
    """Rejects every image (code ``reject_all_images_hit``)."""

    name = "reject_all_images"
    seen: ClassVar[list[ImageSubject]] = []

    async def check(self, subject: ImageSubject) -> RuleFinding | None:
        type(self).seen.append(subject)
        return _finding(self.name, ModerationVerdict.REJECT)


class ReviewAllImages(_ImageDouble):
    """Holds every image for review (code ``review_all_images_hit``)."""

    name = "review_all_images"
    seen: ClassVar[list[ImageSubject]] = []

    async def check(self, subject: ImageSubject) -> RuleFinding | None:
        type(self).seen.append(subject)
        return _finding(self.name, ModerationVerdict.REVIEW)


class UnavailableImages(_ImageDouble):
    """Raises :class:`ModerationUnavailableError` for every image."""

    name = "unavailable_images"
    seen: ClassVar[list[ImageSubject]] = []

    async def check(self, subject: ImageSubject) -> RuleFinding | None:
        type(self).seen.append(subject)
        raise ModerationUnavailableError(UNAVAILABLE_MESSAGE, status_code=503)


def reset() -> None:
    """Forget the subjects every double saw."""
    for double in (
        RejectAllText,
        ReviewAllText,
        UnavailableText,
        RejectAllImages,
        ReviewAllImages,
        UnavailableImages,
    ):
        double.seen.clear()
