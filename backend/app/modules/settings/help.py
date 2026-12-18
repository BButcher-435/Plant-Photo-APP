"""Help content: the usage guide and the texts of the verification-rules page (contract 9.8).

The texts are packaged JSON files in ``help_content/`` (Turkish and English),
loaded once with :mod:`importlib.resources` and validated with Pydantic when
this module is imported, so a broken file fails the application's start-up
(decision D53):

* ``guide.json``: ``{version, sections: [{id, title: {tr, en}, body: {tr, en}}]}``
  with every section of :data:`REQUIRED_GUIDE_SECTIONS`, unique ids;
* ``verification.json``: ``{version, rules, fallback_rule, outcomes,
  rejection_reasons, location_privacy}`` where ``rules``, ``outcomes`` and
  ``rejection_reasons`` map a rule name, an observation status or a rejection
  reason to ``{title, description}`` (each ``{tr, en}``).

Texts are plain text with simple Markdown (``**bold**``, lists, line breaks);
the validator rejects ``<`` so no markup can reach a client. The facts shown
next to the verification texts (rules, weights, thresholds, resolutions) come
from :mod:`app.modules.observations.verification.catalog`, combined by the
help router.
"""

from __future__ import annotations

import re
from importlib import resources
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

__all__ = [
    "GUIDE",
    "HELP_LANGUAGES",
    "REQUIRED_GUIDE_SECTIONS",
    "VERIFICATION_TEXTS",
    "GuideContent",
    "GuideSection",
    "HelpLanguage",
    "LocalizedText",
    "TextEntry",
    "VerificationTexts",
    "load_guide",
    "load_verification_texts",
]

HelpLanguage = Literal["tr", "en"]
HELP_LANGUAGES: Final[tuple[HelpLanguage, ...]] = ("tr", "en")
DEFAULT_HELP_LANGUAGE: Final[HelpLanguage] = "tr"
REQUIRED_GUIDE_SECTIONS: Final = (
    "getting_started",
    "upload",
    "location_privacy",
    "verification",
    "feed_and_social",
    "messages_and_safety",
    "contests_and_badges",
    "account_and_data",
    "support",
)
_CONTENT: Final = resources.files("app.modules.settings") / "help_content"
GUIDE_FILE: Final = "guide.json"
VERIFICATION_FILE: Final = "verification.json"
_SECTION_ID: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")


class _Content(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class LocalizedText(_Content):
    """One text in every help language (plain text with simple Markdown, never ``<``)."""

    tr: str = Field(min_length=1)
    en: str = Field(min_length=1)

    @field_validator("tr", "en")
    @classmethod
    def _plain_text(cls, value: str) -> str:
        if "<" in value:
            msg = "help texts are plain text: '<' is not allowed"
            raise ValueError(msg)
        if not value.strip():
            msg = "help texts must not be blank"
            raise ValueError(msg)
        return value

    def get(self, language: HelpLanguage) -> str:
        return self.tr if language == "tr" else self.en


class GuideSection(_Content):
    id: str
    title: LocalizedText
    body: LocalizedText

    @field_validator("id")
    @classmethod
    def _snake_case(cls, value: str) -> str:
        if not _SECTION_ID.fullmatch(value):
            msg = "a guide section id is snake_case"
            raise ValueError(msg)
        return value


class GuideContent(_Content):
    """``guide.json``: the usage guide."""

    version: str = Field(min_length=1, max_length=32)
    sections: tuple[GuideSection, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _sections_complete(self) -> GuideContent:
        ids = [section.id for section in self.sections]
        if len(set(ids)) != len(ids):
            msg = "guide section ids must be unique"
            raise ValueError(msg)
        missing = sorted(set(REQUIRED_GUIDE_SECTIONS) - set(ids))
        if missing:
            msg = f"the guide lacks the sections {missing}"
            raise ValueError(msg)
        return self


class TextEntry(_Content):
    title: LocalizedText
    description: LocalizedText


class VerificationTexts(_Content):
    """``verification.json``: texts of the verification-rules page.

    ``fallback_rule`` describes a rule without its own entry (a plugin rule).
    """

    version: str = Field(min_length=1, max_length=32)
    rules: dict[str, TextEntry]
    fallback_rule: TextEntry
    outcomes: dict[str, TextEntry]
    rejection_reasons: dict[str, TextEntry]
    location_privacy: TextEntry

    def rule(self, name: str) -> TextEntry:
        """The texts of rule ``name`` (the fallback texts when it has none)."""
        return self.rules.get(name, self.fallback_rule)


def load_guide(text: str | None = None) -> GuideContent:
    """Validate the guide (the packaged ``guide.json`` unless ``text`` is given)."""
    raw = text if text is not None else (_CONTENT / GUIDE_FILE).read_text(encoding="utf-8")
    return GuideContent.model_validate_json(raw)


def load_verification_texts(text: str | None = None) -> VerificationTexts:
    """Validate the verification texts (the packaged ``verification.json`` unless given)."""
    raw = text if text is not None else (_CONTENT / VERIFICATION_FILE).read_text(encoding="utf-8")
    return VerificationTexts.model_validate_json(raw)


# Loaded and validated once, when the help router is imported (start-up).
GUIDE: Final = load_guide()
VERIFICATION_TEXTS: Final = load_verification_texts()
