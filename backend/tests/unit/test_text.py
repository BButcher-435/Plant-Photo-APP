"""User text normalisation (``app.core.text``)."""
# ruff: noqa: RUF001 - Turkish texts (dotless i is a real letter)

from __future__ import annotations

import pytest

from app.core.text import matching_form, normalize_optional_text, normalize_user_text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Spil Dağı'nda sabah sisi  ", "Spil Dağı'nda sabah sisi"),
        ("cafe\u0301", "café"),
        ("ilk\r\nikinci\rüçüncü", "ilk\nikinci\nüçüncü"),
        ("sütun\tdeğer", "sütun\tdeğer"),
        ("a\n\nb", "a\n\nb"),
        ("a\n\n\nb", "a\n\n\nb"),
        ("a\n\n\n\nb", "a\n\n\nb"),
        ("a\n\n\n\n\n\n\nb", "a\n\n\nb"),
        ("a\n \n\t\n  \n\nb", "a\n\n\nb"),
        # Emoji with zero-width joiners survive (U+200D is allowed).
        (
            "aile \U0001f468\u200d\U0001f469\u200d\U0001f467",
            "aile \U0001f468\u200d\U0001f469\u200d\U0001f467",
        ),
    ],
)
def test_texts_are_normalised(raw: str, expected: str) -> None:
    assert normalize_user_text(raw, max_length=100) == expected


@pytest.mark.parametrize("raw", ["", "   ", "\n\t \r\n"])
def test_empty_texts_are_rejected(raw: str) -> None:
    with pytest.raises(ValueError, match="empty"):
        normalize_user_text(raw, max_length=10)


@pytest.mark.parametrize(
    "raw",
    ["nul\x00byte", "bell\x07", "escape\x1b[31m", "c1\x85control", "delete\x7f"],
)
def test_control_characters_are_rejected(raw: str) -> None:
    with pytest.raises(ValueError, match="control characters"):
        normalize_user_text(raw, max_length=100)


@pytest.mark.parametrize(
    "codepoint",
    [
        0x061C,
        0x200E,
        0x200F,
        *range(0x202A, 0x202F),
        *range(0x2060, 0x2065),
        *range(0x2066, 0x206A),
        0xFEFF,
        *range(0xFFF9, 0xFFFC),
    ],
)
def test_directional_and_invisible_formatting_is_rejected(codepoint: int) -> None:
    with pytest.raises(ValueError, match="directional or invisible"):
        normalize_user_text(f"spoof{chr(codepoint)}exe", max_length=100)


def test_single_line_texts_reject_line_breaks_and_tabs() -> None:
    assert normalize_user_text("  tek satır ", max_length=20, multiline=False) == "tek satır"
    for raw in (
        "iki\nsatır",
        "iki\r\nsatır",
        "sekme\tvar",
        "Manisa\u2028Spil",
        "Manisa\u2029Spil Dagi",
    ):
        with pytest.raises(ValueError, match="single line"):
            normalize_user_text(raw, max_length=30, multiline=False)


def test_line_and_paragraph_separators_are_stored_as_line_feeds() -> None:
    assert normalize_user_text("ilk\u2028ikinci\u2029üçüncü", max_length=30) == (
        "ilk\nikinci\nüçüncü"
    )
    # They count as blank lines, so they cannot pad a text with empty paragraphs.
    assert normalize_user_text("a" + "\u2029" * 9 + "b", max_length=10) == "a\n\n\nb"


def test_the_length_is_counted_after_normalisation() -> None:
    assert normalize_user_text("a" * 10 + "   ", max_length=10) == "a" * 10
    # Two code points (e + combining accent) that NFC turns into one character.
    assert normalize_user_text("e\u0301" * 10, max_length=10) == "é" * 10
    # Collapsed blank lines count after the collapse.
    assert normalize_user_text("a" + "\n" * 9 + "b", max_length=5) == "a\n\n\nb"
    with pytest.raises(ValueError, match="at most 10"):
        normalize_user_text("a" * 11, max_length=10)


def test_error_messages_never_quote_the_text() -> None:
    secret = "gizli-metin-123"
    for raw in (secret + "\x00", secret + "\u202e", secret * 10):
        with pytest.raises(ValueError) as caught:
            normalize_user_text(raw, max_length=20)
        assert secret not in str(caught.value)


@pytest.mark.parametrize(("raw", "expected"), [(None, None), ("", None), ("  \n ", None)])
def test_optional_texts_become_none_when_blank(raw: str | None, expected: None) -> None:
    assert normalize_optional_text(raw, max_length=10) is expected


def test_optional_texts_are_normalised_otherwise() -> None:
    assert normalize_optional_text("  merhaba ", max_length=10) == "merhaba"
    with pytest.raises(ValueError, match="single line"):
        normalize_optional_text("a\nb", max_length=10, multiline=False)


# --- matching_form ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("kö\u200btü", "kötü"),  # zero-width space
        ("kö\u00adtü", "kötü"),  # soft hyphen
        ("kö\u2060tü", "kötü"),  # word joiner
        ("a\u115fb\u1160c\u3164d\uffa0e\u034ff", "abcdef"),  # Hangul fillers, CGJ
        ("kö\ufe00tü\ufe0f", "kötü"),  # variation selectors
        ("kö\U000e0100tü\U000e01efx", "kötüx"),  # supplementary variation selectors
        ("a\u180bb\u180cc\u180dd\u180fe", "abcde"),  # Mongolian free variation selectors
        ("a\u17b4b\u17b5c", "abc"),  # Khmer inherent vowels
        ("a\u2065b\ufff0c\ufff8d", "abcd"),  # reserved default-ignorable code points
        ("a\U000e0001b\U000e0041c\U000e007fd", "abcd"),  # tag characters
        ("38.551\ufe0020", "38.55120"),  # inside a number
        ("\uff13\uff18.\uff15\uff15", "38.55"),  # full-width digits (NFKC)
        ("\u0663\u0668,\u0665\u0665", "38,55"),  # Arabic-Indic digits
        ("\u096a\u0968", "42"),  # Devanagari digits
        ("ﬁle", "file"),  # compatibility ligature
    ],
)
def test_matching_form_removes_invisibles_and_maps_digits(raw: str, expected: str) -> None:
    assert matching_form(raw) == expected


def test_matching_form_never_changes_what_is_stored() -> None:
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
    stored = normalize_user_text(f"aile {family}", max_length=20)

    assert stored == f"aile {family}"
    # The matching form drops the joiners (category Cf); the stored text keeps them.
    assert matching_form(stored) == "aile \U0001f468\U0001f469\U0001f467"
