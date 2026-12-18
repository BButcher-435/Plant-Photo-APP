"""Normalisation of user-written text shown to other users.

:func:`normalize_user_text` is the single entry point for post bodies,
comments, direct messages, bios, location labels and other free text: it
returns the form that is stored and rejects text that could hide content or
spoof its direction (control characters, bidirectional overrides, invisible
formatting characters). Request models call it in their validators, so a
rejected text is a 422 validation error.

:func:`matching_form` is the form moderation rules match against (never
stored): compatibility-normalised, every invisible (default-ignorable)
character removed, every decimal digit of any script mapped to its ASCII
digit.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final

__all__ = ["matching_form", "normalize_optional_text", "normalize_user_text"]

# Bidirectional marks (the Arabic letter mark included), embeddings, overrides
# and isolates, invisible operators (word joiner .. invisible plus), interlinear
# annotation characters and the byte order mark: they can reorder or hide text.
_FORBIDDEN_CODEPOINTS: Final = frozenset(
    {0x061C, 0x200E, 0x200F, 0xFEFF}
    | set(range(0x202A, 0x202F))
    | set(range(0x2060, 0x2065))
    | set(range(0x2066, 0x206A))
    | set(range(0xFFF9, 0xFFFC))
)
# Default-ignorable code points (Unicode ``Default_Ignorable_Code_Point``):
# characters a renderer shows as nothing. Besides category Cf they include the
# combining grapheme joiner, the Hangul fillers, the Khmer inherent vowels, the
# Mongolian free variation selectors, the variation selectors (also the
# supplementary ones), the tag block and reserved code points. Kept in stored
# text (emoji presentation and ideographic variation sequences use them),
# removed in the matching form so that none of them can split a word or a
# number.
_DEFAULT_IGNORABLE_RANGES: Final = (
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x061C, 0x061C),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x206F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF0, 0xFFF8),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0000, 0xE0FFF),
)
_DEFAULT_IGNORABLE: Final = frozenset(
    codepoint for first, last in _DEFAULT_IGNORABLE_RANGES for codepoint in range(first, last + 1)
)
# Line and paragraph separators (categories Zl and Zp): line breaks to a
# renderer, so they are stored as LF (and refused where LF is).
_LINE_SEPARATORS: Final = str.maketrans({"\u2028": "\n", "\u2029": "\n"})
# A newline followed by three or more blank lines (possibly holding spaces or tabs).
_EXCESS_BLANK_LINES: Final = re.compile(r"\n(?:[ \t]*\n){3,}")


def _check_characters(value: str, *, multiline: bool) -> None:
    for character in value:
        codepoint = ord(character)
        if character in {"\n", "\t"}:
            if not multiline:
                msg = "text must be a single line"
                raise ValueError(msg)
            continue
        if unicodedata.category(character) == "Cc":
            msg = "text must not contain control characters"
            raise ValueError(msg)
        if codepoint in _FORBIDDEN_CODEPOINTS:
            msg = "text must not contain directional or invisible formatting characters"
            raise ValueError(msg)


def normalize_user_text(value: str, *, max_length: int, multiline: bool = True) -> str:
    """Return the stored form of a user text or raise :class:`ValueError`.

    NFC; CRLF, CR and the line and paragraph separators U+2028 and U+2029
    become LF; leading and trailing whitespace is removed; more than two
    consecutive blank lines collapse to two. Rejected: an empty result; C0/C1
    control characters (LF and TAB allowed only when ``multiline``, so a
    single-line text refuses every line break); U+061C, U+200E, U+200F,
    U+202A..U+202E, U+2060..U+2064, U+2066..U+2069, U+FEFF and
    U+FFF9..U+FFFB; more than ``max_length`` characters after normalisation.
    Error messages never quote the text.
    """
    text = (
        unicodedata.normalize("NFC", value)
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .translate(_LINE_SEPARATORS)
    )
    text = text.strip()
    if not text:
        msg = "text must not be empty"
        raise ValueError(msg)
    _check_characters(text, multiline=multiline)
    if multiline:
        text = _EXCESS_BLANK_LINES.sub("\n\n\n", text)
    if len(text) > max_length:
        msg = f"text must be at most {max_length} characters"
        raise ValueError(msg)
    return text


def normalize_optional_text(
    value: str | None, *, max_length: int, multiline: bool = True
) -> str | None:
    """``None`` for ``None`` or a blank text, else :func:`normalize_user_text`."""
    if value is None or not value.strip():
        return None
    return normalize_user_text(value, max_length=max_length, multiline=multiline)


def matching_form(value: str) -> str:
    """The form moderation rules match on; the stored text is never changed.

    NFKC; every character of Unicode category ``Cf`` (zero-width space and
    joiners, soft hyphen, word joiner, ...) and every other default-ignorable
    code point (U+034F, the Hangul fillers, U+17B4/U+17B5, the Mongolian free
    variation selectors, the variation selectors U+FE00..U+FE0F and
    U+E0100..U+E01EF, U+2065, U+FFF0..U+FFF8, ...) removed; every character
    with a decimal digit value (any script) mapped to its ASCII digit.
    """
    folded = unicodedata.normalize("NFKC", value)
    characters: list[str] = []
    for character in folded:
        if ord(character) in _DEFAULT_IGNORABLE or unicodedata.category(character) == "Cf":
            continue
        digit = unicodedata.decimal(character, None)
        characters.append(str(digit) if digit is not None else character)
    return "".join(characters)
