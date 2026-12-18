"""Built-in rules of the ``ContentModerationPipeline`` (Phase 4 contract 7.1.4 and 15.3).

Text rules (each matches on :func:`app.core.text.matching_form` of the text,
then applies its own normalisation; the stored text never changes):

1. ``blocked_terms`` (v1), every surface: ``REJECT``, code ``blocked_terms``,
   category ``ABUSE``, details ``{"matches": n}``. Terms come from
   ``app/core/data/blocked_terms.txt`` (or ``moderation.blocked_terms_path``)
   plus ``moderation.blocked_terms_extra``; see :class:`TermList` for the
   syntax and the matching normalisation.
2. ``link_limit`` (v1), every surface, category ``SPAM``: URLs are counted in
   their ``scheme://`` and ``www.`` forms; a host equal to or under a
   ``moderation.blocked_link_domains`` entry is ``REJECT`` ``blocked_link``,
   more links than ``moderation.max_links[surface]`` is ``REJECT``
   ``too_many_links``. Details ``{"links": n, "max": m}``.
3. ``coordinate_disclosure`` (v1), surfaces ``post``, ``comment``
   (``REVIEW``) and ``profile``, ``identity``, ``observation_note``
   (``REJECT``), category ``SENSITIVE_LOCATION`` (FOG-6): decimal-degree
   pairs (also separated by dashes, bars, colons, ``ve``/``and`` or
   latitude/longitude labels), DMS pairs (also without unit symbols when both
   values carry a hemisphere), ``geo:`` URIs and map links that carry a
   position. Details ``{"kind": "decimal" | "dms" | "geo_uri" | "map_link"}``.
4. ``reserved_names`` (v1), surface ``identity`` only: ``REJECT``, code
   ``reserved_name``, category ``ABUSE``, details ``{}``; staff and service
   words of ``app/core/data/reserved_names.txt`` matched like blocked terms
   (the brand also inside a word: ``*circuif*``).

The matching form (:func:`fold_text`) removes every invisible
(default-ignorable) character and every combining mark and reads look-alike
letters of other scripts (``app/core/data/latin_confusables.txt``) as the
Latin letters they render as, so no invisible character, accent or
homoglyph splits or disguises a listed word or a number.

Image rule:

5. ``image_labels`` (v1), surfaces ``post``, ``message``, ``profile``
   (avatars), category ``INAPPROPRIATE``: asks the configured
   :class:`~app.core.moderation.ImageModerationAdapter`; for each label of
   ``moderation.image_thresholds`` a score at or above ``reject`` is
   ``REJECT``, at or above ``review`` is ``REVIEW`` (code ``image_<label>``,
   details ``{"label": l, "score": s}`` rounded to 3 decimals). Labels
   without a threshold are ignored. A failing or misbehaving classifier is
   :class:`~app.core.moderation.ModerationUnavailableError` (each surface
   then applies its outage policy).

Complexity: every text rule is linear in the length of the text. Texts are
tokenised in one pass; the regular expressions use only bounded quantifiers or
single quantifiers that are not nested inside another repetition, and they
anchor on literal characters, so no input can make them backtrack
exponentially (a unit test times adversarial 5,000-character inputs).

Details never hold matched text, a URL or a number taken from the content.

:data:`BUILTIN_RULES` maps the rule names to their factories; it is the
default ``builtins`` of :func:`app.core.moderation.build_moderation_pipeline`.
Every rule class is also loadable by import path (``from_settings``).
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from importlib import resources
from itertools import chain, groupby, pairwise
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, Literal

import structlog

from app.core.moderation import (
    BuiltinFactory,
    ContentSurface,
    ImageModerationAdapter,
    ImageSubject,
    ModerationCategory,
    ModerationUnavailableError,
    ModerationVerdict,
    RuleFinding,
    RuleKind,
    TextSubject,
    load_image_adapter,
)
from app.core.text import matching_form

if TYPE_CHECKING:
    from app.core.config import ImageLabelThreshold, Settings

__all__ = [
    "BLOCKED_TERMS_FILE",
    "BUILTIN_RULES",
    "INFIX_MIN_LETTERS",
    "LATIN_CONFUSABLES_FILE",
    "RESERVED_NAMES_FILE",
    "STEM_MIN_LETTERS",
    "BlockedTermsRule",
    "CoordinateDetector",
    "CoordinateDisclosureRule",
    "CoordinateKind",
    "ImageLabelsRule",
    "LinkLimitRule",
    "ReservedNamesRule",
    "TermList",
    "find_link_hosts",
    "fold_text",
    "latin_confusables",
    "load_blocked_terms",
    "load_reserved_names",
]

logger = structlog.get_logger(__name__)

_DATA_FILES: Final = resources.files("app.core") / "data"
BLOCKED_TERMS_FILE: Final = "blocked_terms.txt"
RESERVED_NAMES_FILE: Final = "reserved_names.txt"

# --- Matching normalisation -----------------------------------------------------------------

# Turkish-aware case folding: dotted and dotless, upper and lower case i are one letter.
_TURKISH_I: Final = str.maketrans({"I": "i", "\u0130": "i", "\u0131": "i"})
LATIN_CONFUSABLES_FILE: Final = "latin_confusables.txt"
# Nonspacing and enclosing marks: removed after the canonical decomposition
# (accents, and marks of combining class 0 that a renderer shows over a letter
# or as nothing; none of them may split a word).
_MARK_CATEGORIES: Final = frozenset({"Mn", "Me"})
_LEETSPEAK: Final = str.maketrans(
    {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"}
)
# Letter runs are collapsed to this length ("siiiik" and "siik" are one form).
_MAX_RUN: Final = 2
# A stem ("stem*") needs at least this many letters after normalisation, a
# doubled letter counting once (shorter stems match ordinary words).
STEM_MIN_LETTERS: Final = 4
# A contained word ("*word*") needs at least this many letters after
# normalisation (shorter ones occur inside ordinary words).
INFIX_MIN_LETTERS: Final = 6


def _parse_confusables(text: str) -> dict[int, str]:
    """The ``code point -> letter`` table of ``latin_confusables.txt``; ValueError if invalid."""
    table: dict[int, str] = {}
    for number, entry in enumerate(_entries(text), start=1):
        fields = entry.split("#", 1)[0].split()
        if len(fields) != 2:
            msg = f"{LATIN_CONFUSABLES_FILE}: entry {number}: expected a code point and a letter"
            raise ValueError(msg)
        codepoint, letter = int(fields[0], 16), fields[1]
        if not ("a" <= letter <= "z" and len(letter) == 1) or codepoint < 0x80:
            msg = f"{LATIN_CONFUSABLES_FILE}: entry {number}: invalid mapping"
            raise ValueError(msg)
        if codepoint in table:
            msg = f"{LATIN_CONFUSABLES_FILE}: entry {number}: duplicate code point"
            raise ValueError(msg)
        table[codepoint] = letter
    return table


@cache
def latin_confusables() -> Mapping[int, str]:
    """Characters that render like a Latin letter, mapped to it (``latin_confusables.txt``)."""
    text = (_DATA_FILES / LATIN_CONFUSABLES_FILE).read_text(encoding="utf-8")
    return MappingProxyType(_parse_confusables(text))


def fold_text(value: str) -> str:
    """The text as the term rules see it (not stored, never logged).

    :func:`~app.core.text.matching_form` (NFKC, every invisible character
    removed, every decimal digit ASCII); look-alike letters of other scripts
    (Greek, Cyrillic, Armenian, Cherokee, Lisu, IPA and small capitals, see
    ``latin_confusables.txt``) mapped to the Latin letter they render as,
    before and after case folding (so ``\u0397`` reads as ``h`` while ``\u03b7``
    reads as ``n``); Turkish-aware case folding (``I``, ``\u0130``,
    ``\u0131`` and ``i`` are all ``i``); every nonspacing or enclosing mark
    removed after the canonical decomposition, so diacritics disappear
    (``ç ş ğ ö ü â`` become ``c s g o u a``) and no mark splits a word.
    Leetspeak and letter runs are handled by the tokeniser.
    """
    confusables = latin_confusables()
    folded = (
        matching_form(value)
        .translate(confusables)
        .translate(_TURKISH_I)
        .casefold()
        .translate(confusables)
    )
    decomposed = unicodedata.normalize("NFD", folded)
    return "".join(
        character
        for character in decomposed
        if unicodedata.category(character) not in _MARK_CATEGORIES
    )


@dataclass(frozen=True, slots=True)
class _Word:
    """A token: its letters with each run squeezed to one, and the run lengths (at most 2)."""

    squeezed: str
    counts: tuple[int, ...]

    @property
    def single(self) -> bool:
        """Whether no letter is doubled (then only ``squeezed`` matters)."""
        return all(count == 1 for count in self.counts)


# A letter followed by the same letter (a run); and the letters of a text.
_DOUBLED: Final = re.compile(r"(.)\1")
_LETTERS: Final = re.compile(r"[^\W\d_]+")


def _word(token: str) -> _Word:
    if _DOUBLED.search(token) is None:
        return _Word(token, (1,) * len(token))
    letters: list[str] = []
    counts: list[int] = []
    for letter, run in groupby(token):
        letters.append(letter)
        counts.append(min(sum(1 for _ in run), _MAX_RUN))
    return _Word("".join(letters), tuple(counts))


def _tokens(folded: str) -> list[_Word]:
    """The maximal runs of letters of ``folded`` (everything else separates tokens).

    Repeated tokens are analysed once per call (a dictionary local to the call).
    """
    seen: dict[str, _Word] = {}
    words: list[_Word] = []
    for match in _LETTERS.finditer(folded):
        token = match[0]
        word = seen.get(token)
        if word is None:
            word = seen[token] = _word(token)
        words.append(word)
    return words


@dataclass(frozen=True, slots=True)
class _Pattern:
    """One word of a term: an exact token, a stem or a contained word."""

    word: _Word
    stem: bool
    infix: bool = False

    def matches(self, token: _Word) -> bool:
        """Same letters (a stem: a prefix), and no run of the pattern longer than the token's.

        Run lengths are compared after collapsing to two, so ``fuuuck`` matches
        ``fuck`` while ``as`` does not match ``ass``. A contained word matches
        every token whose squeezed letters contain its squeezed letters.
        """
        if self.infix:
            return self.word.squeezed in token.squeezed
        if self.stem:
            if not token.squeezed.startswith(self.word.squeezed):
                return False
        elif token.squeezed != self.word.squeezed:
            return False
        if self.word.single:
            return True
        return all(
            wanted <= found for wanted, found in zip(self.word.counts, token.counts, strict=False)
        )


@dataclass(frozen=True, slots=True)
class _Term:
    """A listed term: one pattern per word (a phrase matches consecutive tokens)."""

    patterns: tuple[_Pattern, ...]

    def matches_at(self, tokens: Sequence[_Word], index: int) -> bool:
        if index + len(self.patterns) > len(tokens):
            return False
        for offset, pattern in enumerate(self.patterns):
            if not pattern.matches(tokens[index + offset]):
                return False
        return True


def _parse_infix(entry: str) -> _Term:
    """A ``*word*`` entry: one word, matched inside any token; ValueError if invalid."""
    body = entry[1:-1] if len(entry) > 1 and entry.endswith("*") else ""
    if not body or "*" in body or any(character.isspace() for character in body):
        msg = "a contained word is one word between two '*'"
        raise ValueError(msg)
    words = _tokens(fold_text(body).translate(_LEETSPEAK))
    if len(words) != 1 or len(words[0].squeezed) < INFIX_MIN_LETTERS:
        msg = f"a contained word needs one word of at least {INFIX_MIN_LETTERS} letters"
        raise ValueError(msg)
    return _Term((_Pattern(words[0], stem=False, infix=True),))


def _parse_term(entry: str) -> _Term:
    """One line of the term syntax (module docstring of the data files); ValueError if invalid."""
    if entry.startswith("*"):
        return _parse_infix(entry)
    patterns: list[_Pattern] = []
    for raw in entry.split():
        stem = raw.endswith("*")
        body = raw[:-1] if stem else raw
        if "*" in body:
            msg = "'*' may only end a word"
            raise ValueError(msg)
        words = _tokens(fold_text(body).translate(_LEETSPEAK))
        if not words:
            msg = "a term word must contain letters"
            raise ValueError(msg)
        patterns.extend(_Pattern(word, stem=False) for word in words[:-1])
        last = words[-1]
        if stem and len(last.squeezed) < STEM_MIN_LETTERS:
            msg = f"a stem needs at least {STEM_MIN_LETTERS} letters after normalisation"
            raise ValueError(msg)
        patterns.append(_Pattern(last, stem=stem))
    if not patterns:
        msg = "a term must not be empty"
        raise ValueError(msg)
    return _Term(tuple(patterns))


def _entries(text: str) -> list[str]:
    """The term lines of a data file (blank lines and ``#`` comments skipped)."""
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


class TermList:
    """Compiled terms, matched against the tokens of a text in linear time.

    Syntax (``blocked_terms.txt``, ``reserved_names.txt`` and the extras): one
    term per entry; a term matches whole tokens; a multi-word term matches the
    same sequence of tokens; ``stem*`` matches tokens that start with the stem
    (at least :data:`STEM_MIN_LETTERS` letters after normalisation);
    ``*word*`` (one word, at least :data:`INFIX_MIN_LETTERS` letters) matches
    every token that contains it (``thecircuifteam``).

    Matching normalisation: :func:`fold_text`, then tokens are maximal runs of
    letters, with letter runs collapsed to two. A text is tokenised twice:
    with leetspeak (``0 1 3 4 5 7 @ $`` read as ``o i e a s t a s``: ``s1kerim``)
    and with every digit and symbol separating tokens (``admin123``); the
    larger match count wins. Each token starts at most one match.
    """

    def __init__(self, terms: Iterable[_Term]) -> None:
        self._exact: dict[str, list[_Term]] = {}
        self._stems: dict[str, list[_Term]] = {}
        self._infixes: list[_Term] = []
        unique = list(dict.fromkeys(terms))
        for term in unique:
            first = term.patterns[0]
            if first.infix:
                self._infixes.append(term)
            elif first.stem:
                key = first.word.squeezed[:STEM_MIN_LETTERS]
                self._stems.setdefault(key, []).append(term)
            else:
                self._exact.setdefault(first.word.squeezed, []).append(term)
        self._size = len(unique)

    @classmethod
    def parse(cls, entries: Iterable[str], *, source: str) -> TermList:
        """Compile ``entries``; :class:`ValueError` naming ``source`` and the entry number."""
        terms: list[_Term] = []
        for number, entry in enumerate(entries, start=1):
            try:
                terms.append(_parse_term(entry))
            except ValueError as exc:
                msg = f"{source}: term {number}: {exc}"
                raise ValueError(msg) from None
        return cls(terms)

    def __len__(self) -> int:
        return self._size

    def __add__(self, other: TermList) -> TermList:
        return TermList(chain(self._all(), other._all()))

    def _all(self) -> Iterable[_Term]:
        return chain(
            chain.from_iterable(self._exact.values()), *self._stems.values(), self._infixes
        )

    def count_matches(self, text: str) -> int:
        """How many tokens of ``text`` start a listed term (0: no match)."""
        if not self._size:
            return 0
        folded = fold_text(text)
        return max(self._count(_tokens(folded.translate(_LEETSPEAK))), self._count(_tokens(folded)))

    def _count(self, tokens: Sequence[_Word]) -> int:
        count = 0
        for index, token in enumerate(tokens):
            candidates = chain(
                self._exact.get(token.squeezed, ()),
                self._stems.get(token.squeezed[:STEM_MIN_LETTERS], ()),
                self._infixes,
            )
            if any(term.matches_at(tokens, index) for term in candidates):
                count += 1
        return count


@cache
def _bundled_terms(name: str) -> TermList:
    text = (_DATA_FILES / name).read_text(encoding="utf-8")
    return TermList.parse(_entries(text), source=name)


def load_blocked_terms(*, path: str | None, extra: Sequence[str]) -> TermList:
    """The blocked terms: the bundled list (or the file at ``path``) plus ``extra``.

    :class:`ValueError` for an unreadable file or an invalid term (the
    pipeline build turns it into a start-up failure).
    """
    if path is None:
        base = _bundled_terms(BLOCKED_TERMS_FILE)
    else:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError as exc:
            msg = f"moderation.blocked_terms_path cannot be read: {type(exc).__name__}"
            raise ValueError(msg) from None
        base = TermList.parse(_entries(text), source="moderation.blocked_terms_path")
    if not extra:
        return base
    return base + TermList.parse(extra, source="moderation.blocked_terms_extra")


def load_reserved_names() -> TermList:
    """The reserved staff and service words (bundled ``reserved_names.txt``)."""
    return _bundled_terms(RESERVED_NAMES_FILE)


def _finding(
    rule: type[_BuiltinRule],
    *,
    verdict: ModerationVerdict,
    code: str,
    category: ModerationCategory,
    details: Mapping[str, object],
) -> RuleFinding:
    return RuleFinding(
        rule=rule.name,
        version=rule.version,
        verdict=verdict,
        code=code,
        category=category,
        details=dict(details),
    )


class _BuiltinRule:
    """Class attributes every built-in rule declares (the findings carry them)."""

    name: ClassVar[str]
    version: ClassVar[str]


# --- blocked_terms and reserved_names ---------------------------------------------------------


class BlockedTermsRule(_BuiltinRule):
    """``blocked_terms``: listed profanities and slurs on every surface (``REJECT``)."""

    name: ClassVar[str] = "blocked_terms"
    version: ClassVar[str] = "1"
    kind: ClassVar[RuleKind] = "text"
    surfaces: ClassVar[frozenset[ContentSurface]] = frozenset(ContentSurface)

    def __init__(self, terms: TermList) -> None:
        self._terms = terms

    @classmethod
    def from_settings(cls, settings: Settings) -> BlockedTermsRule:
        moderation = settings.moderation
        return cls(
            load_blocked_terms(
                path=moderation.blocked_terms_path, extra=moderation.blocked_terms_extra
            )
        )

    async def check(self, subject: TextSubject) -> RuleFinding | None:
        matches = self._terms.count_matches(subject.text)
        if not matches:
            return None
        return _finding(
            type(self),
            verdict=ModerationVerdict.REJECT,
            code="blocked_terms",
            category=ModerationCategory.ABUSE,
            details={"matches": matches},
        )


class ReservedNamesRule(_BuiltinRule):
    """``reserved_names``: staff and service words in usernames and display names (``REJECT``)."""

    name: ClassVar[str] = "reserved_names"
    version: ClassVar[str] = "1"
    kind: ClassVar[RuleKind] = "text"
    surfaces: ClassVar[frozenset[ContentSurface]] = frozenset({ContentSurface.IDENTITY})

    def __init__(self, terms: TermList) -> None:
        self._terms = terms

    @classmethod
    def from_settings(cls, settings: Settings) -> ReservedNamesRule:
        return cls(load_reserved_names())

    async def check(self, subject: TextSubject) -> RuleFinding | None:
        if not self._terms.count_matches(subject.text):
            return None
        return _finding(
            type(self),
            verdict=ModerationVerdict.REJECT,
            code="reserved_name",
            category=ModerationCategory.ABUSE,
            details={},
        )


# --- link_limit -------------------------------------------------------------------------------

_SCHEME_CHARACTERS: Final = frozenset("abcdefghijklmnopqrstuvwxyz0123456789+.-")
_MAX_SCHEME_LENGTH: Final = 32
_MAX_HOST_LENGTH: Final = 255
# Characters that end the host part of a URL (whitespace ends it too).
_HOST_TERMINATORS: Final = frozenset("/?#\\<>\"'`()[]{}|^,;")
_SCHEME_SEPARATOR: Final = "://"
_WWW: Final = "www."


def _is_host_character(character: str) -> bool:
    return character.isalnum() or character in ".-_@"


def _host_at(text: str, start: int) -> str:
    """The host of the URL whose authority starts at ``start`` ('' when there is none)."""
    end = start
    limit = min(len(text), start + _MAX_HOST_LENGTH)
    while end < limit and not text[end].isspace() and text[end] not in _HOST_TERMINATORS:
        end += 1
    host = text[start:end].rpartition("@")[2].partition(":")[0].strip(".")
    if not any(character.isalnum() for character in host):
        return ""
    if not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError:
            return host
    return host


def _scheme_start(text: str, separator: int) -> int | None:
    """Where the scheme before ``://`` at ``separator`` starts (``None``: no scheme)."""
    start = separator
    while (
        start > 0
        and separator - start < _MAX_SCHEME_LENGTH
        and text[start - 1] in _SCHEME_CHARACTERS
    ):
        start -= 1
    while start < separator and not "a" <= text[start] <= "z":
        start += 1
    return start if start < separator else None


def find_link_hosts(text: str) -> list[str]:
    """The hosts of the links in ``text`` (``scheme://`` and ``www.`` forms), in order.

    Linear: every occurrence of ``://`` and ``www.`` is examined once and a
    host is read for at most 255 characters. Hosts are lower case (IDNA for
    non-ASCII names), without user information, port or trailing dot.
    """
    lowered = matching_form(text).lower()
    hosts: list[tuple[int, str]] = []
    authority_starts: set[int] = set()
    position = lowered.find(_SCHEME_SEPARATOR)
    while position != -1:
        if _scheme_start(lowered, position) is not None:
            authority = position + len(_SCHEME_SEPARATOR)
            host = _host_at(lowered, authority)
            if host:
                hosts.append((position, host))
                authority_starts.add(authority)
        position = lowered.find(_SCHEME_SEPARATOR, position + len(_SCHEME_SEPARATOR))
    position = lowered.find(_WWW)
    while position != -1:
        if position not in authority_starts and (
            position == 0 or not _is_host_character(lowered[position - 1])
        ):
            host = _host_at(lowered, position)
            if len(host) > len(_WWW):
                hosts.append((position, host))
        position = lowered.find(_WWW, position + len(_WWW))
    return [host for _, host in sorted(hosts)]


def _host_under(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


class LinkLimitRule(_BuiltinRule):
    """``link_limit``: too many links for the surface or a blocked domain (``REJECT``)."""

    name: ClassVar[str] = "link_limit"
    version: ClassVar[str] = "1"
    kind: ClassVar[RuleKind] = "text"
    surfaces: ClassVar[frozenset[ContentSurface]] = frozenset(ContentSurface)

    def __init__(
        self, *, max_links: Mapping[str, int], blocked_domains: Iterable[str] = ()
    ) -> None:
        self._max_links = {surface: max_links[surface.value] for surface in ContentSurface}
        self._blocked = tuple(dict.fromkeys(domain.lower() for domain in blocked_domains))

    @classmethod
    def from_settings(cls, settings: Settings) -> LinkLimitRule:
        moderation = settings.moderation
        return cls(max_links=moderation.max_links, blocked_domains=moderation.blocked_link_domains)

    async def check(self, subject: TextSubject) -> RuleFinding | None:
        hosts = find_link_hosts(subject.text)
        if not hosts:
            return None
        limit = self._max_links[subject.surface]
        details = {"links": len(hosts), "max": limit}
        if any(_host_under(host, domain) for host in hosts for domain in self._blocked):
            code = "blocked_link"
        elif len(hosts) > limit:
            code = "too_many_links"
        else:
            return None
        return _finding(
            type(self),
            verdict=ModerationVerdict.REJECT,
            code=code,
            category=ModerationCategory.SPAM,
            details=details,
        )


# --- coordinate_disclosure ------------------------------------------------------------------

CoordinateKind = Literal["decimal", "dms", "geo_uri", "map_link"]

# Prime and quote look-alikes used for minutes and seconds.
_PRIMES: Final = str.maketrans(
    {
        "\u2032": "'",
        "\u2019": "'",
        "\u2018": "'",
        "\u00b4": "'",
        "`": "'",
        "\u2033": '"',
        "\u201c": '"',
        "\u201d": '"',
    }
)
# Hemisphere names and letters, folded (Turkish: Kuzey, Guney, Dogu, Bati).
_LATITUDE_HEMISPHERES: Final = frozenset({"n", "s", "k", "g", "north", "south", "kuzey", "guney"})
_LONGITUDE_HEMISPHERES: Final = frozenset({"e", "w", "d", "b", "east", "west", "dogu", "bati"})
_HEMISPHERE_NAMES: Final = r"kuzey|guney|dogu|bati|north|south|east|west|[nsewkgdb]"
_HEMISPHERE: Final = rf"(?:{_HEMISPHERE_NAMES})"
_NUMBER: Final = r"[+-]?\d{1,3}\.\d{1,30}"
_DMS: Final = re.compile(
    r"(?<![a-z0-9])"
    rf"(?:(?P<pre>{_HEMISPHERE})\s{{0,2}})?"
    r"(?P<deg>\d{1,3})\s{0,2}[°o]\s{0,2}"
    r"(?P<min>\d{1,2}(?:[.,]\d{1,6})?)\s{0,2}'"
    r"(?:\s{0,2}(?P<sec>\d{1,2}(?:[.,]\d{1,6})?)\s{0,2}(?:\"|''))?"
    rf"(?:\s{{0,2}}(?P<post>{_HEMISPHERE})(?![a-z]))?"
)
# Degree-minute(-second) values written without unit symbols ("38 33 04 N",
# "38:33.07 N", "K 38 33 04"): the hemisphere is required, after (post) or
# before (pre) the numbers.
_DMS_PARTS: Final = (
    r"(?P<deg>\d{1,3})[\s:]{1,2}(?P<min>\d{1,2}(?:[.,]\d{1,6})?)"
    r"(?:[\s:]{1,2}(?P<sec>\d{1,2}(?:[.,]\d{1,6})?))?"
)
_DMS_PLAIN_POST: Final = re.compile(
    rf"(?<![a-z0-9.,:]){_DMS_PARTS}\s{{0,2}}(?P<post>{_HEMISPHERE})(?![a-z0-9])"
)
_DMS_PLAIN_PRE: Final = re.compile(
    rf"(?<![a-z0-9])(?P<pre>{_HEMISPHERE})\s{{0,2}}{_DMS_PARTS}(?![0-9]|[.,:]\d)"
)
# Labels and connectors written between the two numbers of a position
# (Turkish and English); each must be a whole word.
_GAP_WORD: Final = (
    rf"(?:latitude|longitude|enlem|boylam|lat|lon|lng|long|ve|and|ile|{_HEMISPHERE_NAMES})"
    r"(?![a-z])"
)
# What may stand between the two numbers of a pair: at most six separators,
# labels or connectors with spaces around them: a degree sign; a comma,
# semicolon, slash, vertical bar, colon, equals sign, ampersand, tilde or
# dash; a hemisphere; a latitude or longitude label; "ve", "and" or "ile".
# Every repetition is bounded and each alternative is a single character or a
# whole word, so the match stays linear.
_PAIR_GAP: Final = re.compile(
    rf"\s{{0,3}}(?:(?:[°,;/|:=&~\-\u2010-\u2015\u2212]|{_GAP_WORD})\s{{0,3}}){{0,6}}"
)
_GEO_URI: Final = re.compile(r"(?<![a-z0-9])geo:\s{0,2}[+-]?\d")
_MAP_LINK: Final = re.compile(
    r"(?:@|[?&#;](?:q|ll|sll|query|center|daddr|saddr|destination|cp)=)"
    rf"\s{{0,2}}(?P<a>{_NUMBER})\s{{0,2}}(?:,|%2c|\+|~)\s{{0,2}}(?P<b>{_NUMBER})"
)
_OSM_LINK: Final = re.compile(
    rf"(?:[?&]mlat=\s{{0,2}}(?P<lat>{_NUMBER})|#map=\d{{1,2}}/(?P<a>{_NUMBER})/(?P<b>{_NUMBER}))"
)
_MAX_LATITUDE: Final = 90.0
_MAX_LONGITUDE: Final = 180.0
_MINUTES_PER_DEGREE: Final = 60.0


def _number(text: str) -> float:
    return float(text.replace(",", "."))


def _is_pair(first: float, second: float) -> bool:
    """A latitude and a longitude in either order."""
    a, b = abs(first), abs(second)
    return (a <= _MAX_LATITUDE and b <= _MAX_LONGITUDE) or (
        a <= _MAX_LONGITUDE and b <= _MAX_LATITUDE
    )


@dataclass(frozen=True, slots=True)
class _Dms:
    start: int
    end: int
    degrees: float
    hemisphere: str | None


def _dms(match: re.Match[str]) -> _Dms | None:
    groups = match.groupdict()
    minutes = _number(match["min"])
    seconds = _number(match["sec"]) if match["sec"] is not None else 0.0
    if minutes >= _MINUTES_PER_DEGREE or seconds >= _MINUTES_PER_DEGREE:
        return None
    return _Dms(
        start=match.start(),
        end=match.end(),
        degrees=float(match["deg"]),
        hemisphere=groups.get("pre") or groups.get("post"),
    )


def _dms_pair(first: _Dms, second: _Dms) -> bool:
    hemispheres = (first.hemisphere, second.hemisphere)
    if hemispheres[0] is not None and hemispheres[1] is not None:
        kinds = {
            "lat" if hemisphere in _LATITUDE_HEMISPHERES else "lon" for hemisphere in hemispheres
        }
        if kinds != {"lat", "lon"}:
            return False
    for latitude, longitude in ((first, second), (second, first)):
        if (
            latitude.degrees <= _MAX_LATITUDE
            and longitude.degrees <= _MAX_LONGITUDE
            and latitude.hemisphere not in _LONGITUDE_HEMISPHERES
            and longitude.hemisphere not in _LATITUDE_HEMISPHERES
        ):
            return True
    return False


def _plain_dms_pair(first: _Dms, second: _Dms) -> bool:
    """Two values without unit symbols: one latitude and one longitude hemisphere."""
    if first.hemisphere is None or second.hemisphere is None:
        return False
    return (
        (first.hemisphere in _LATITUDE_HEMISPHERES) != (second.hemisphere in _LATITUDE_HEMISPHERES)
    ) and _dms_pair(first, second)


class CoordinateDetector:
    """Finds a disclosed position in a text (``None`` when there is none).

    Kinds, checked in this order:

    * ``map_link``: ``@lat,lon``, ``q=``, ``ll=``, ``center=``, ... parameters
      of map links, OpenStreetMap ``mlat=`` and ``#map=zoom/lat/lon``;
    * ``geo_uri``: ``geo:`` followed by a number;
    * ``dms``: two degree-minute(-second) values (``38°33'04"N 27°24'05"E``,
      also with the Turkish hemispheres K/G/D/B and before the number), or
      two values without unit symbols that both carry a hemisphere, one of
      latitude and one of longitude (``38 33 04 N 27 24 05 E``);
    * ``decimal``: two decimal degrees with ``.`` or ``,`` decimals, each with
      at least ``min_decimals`` decimals, a latitude and a longitude in either
      order.

    Between the two values of a pair may stand only spaces and at most six
    separators (a degree sign, ``, ; / | : = & ~``, a dash), hemispheres,
    latitude and longitude labels (``lat``, ``lon``, ``enlem``, ``boylam``,
    ...) and the connectors ``ve``, ``and``, ``ile``: ``38.55120 - 27.40130``,
    ``enlem 38.55120 boylam 27.40130``, ``lat: 38.5512, lon: 27.4013``.

    Dates, times, prices, version numbers and single numbers never match:
    every pair needs two numbers in coordinate ranges, and a number that is
    part of a dotted sequence (``1.2.3``, ``12.05.2024``) is not a decimal.
    """

    def __init__(self, min_decimals: int) -> None:
        self._dot = re.compile(rf"(?<![\d.])[+-]?\d{{1,3}}\.\d{{{min_decimals},}}(?!\d|\.\d)")
        self._comma = re.compile(rf"(?<![\d.,])[+-]?\d{{1,3}},\d{{{min_decimals},}}(?!\d|[.,]\d)")

    def find(self, text: str) -> CoordinateKind | None:
        folded = fold_text(text.translate(_PRIMES))
        if self._map_link(folded):
            return "map_link"
        if _GEO_URI.search(folded):
            return "geo_uri"
        if self._dms(folded):
            return "dms"
        if self._decimal(folded):
            return "decimal"
        return None

    @staticmethod
    def _map_link(folded: str) -> bool:
        for match in _MAP_LINK.finditer(folded):
            if _is_pair(_number(match["a"]), _number(match["b"])):
                return True
        for match in _OSM_LINK.finditer(folded):
            if match["lat"] is not None:
                if abs(_number(match["lat"])) <= _MAX_LATITUDE:
                    return True
            elif _is_pair(_number(match["a"]), _number(match["b"])):
                return True
        return False

    @staticmethod
    def _dms(folded: str) -> bool:
        values = [value for match in _DMS.finditer(folded) if (value := _dms(match)) is not None]
        if any(
            _PAIR_GAP.fullmatch(folded, first.end, second.start) and _dms_pair(first, second)
            for first, second in pairwise(values)
        ):
            return True
        for pattern in (_DMS_PLAIN_POST, _DMS_PLAIN_PRE):
            plain = [
                value for match in pattern.finditer(folded) if (value := _dms(match)) is not None
            ]
            if any(
                _PAIR_GAP.fullmatch(folded, first.end, second.start)
                and _plain_dms_pair(first, second)
                for first, second in pairwise(plain)
            ):
                return True
        return False

    def _decimal(self, folded: str) -> bool:
        numbers = sorted(
            chain(self._dot.finditer(folded), self._comma.finditer(folded)),
            key=lambda match: match.start(),
        )
        return any(
            first.end() <= second.start()
            and _PAIR_GAP.fullmatch(folded, first.end(), second.start())
            and _is_pair(_number(first[0]), _number(second[0]))
            for first, second in pairwise(numbers)
        )


class CoordinateDisclosureRule(_BuiltinRule):
    """``coordinate_disclosure``: positions in public text (FOG-6).

    ``REVIEW`` on posts and comments (a moderator decides), ``REJECT`` on
    profiles, identities and observation notes.
    """

    name: ClassVar[str] = "coordinate_disclosure"
    version: ClassVar[str] = "1"
    kind: ClassVar[RuleKind] = "text"
    surfaces: ClassVar[frozenset[ContentSurface]] = frozenset(
        {
            ContentSurface.POST,
            ContentSurface.COMMENT,
            ContentSurface.PROFILE,
            ContentSurface.IDENTITY,
            ContentSurface.OBSERVATION_NOTE,
        }
    )
    review_surfaces: ClassVar[frozenset[ContentSurface]] = frozenset(
        {ContentSurface.POST, ContentSurface.COMMENT}
    )

    def __init__(self, *, min_decimals: int) -> None:
        self._detector = CoordinateDetector(min_decimals)

    @classmethod
    def from_settings(cls, settings: Settings) -> CoordinateDisclosureRule:
        return cls(min_decimals=settings.moderation.coordinate_min_decimals)

    async def check(self, subject: TextSubject) -> RuleFinding | None:
        kind = self._detector.find(subject.text)
        if kind is None:
            return None
        verdict = (
            ModerationVerdict.REVIEW
            if subject.surface in self.review_surfaces
            else ModerationVerdict.REJECT
        )
        return _finding(
            type(self),
            verdict=verdict,
            code="coordinate_disclosure",
            category=ModerationCategory.SENSITIVE_LOCATION,
            details={"kind": kind},
        )


# --- image_labels ---------------------------------------------------------------------------

_SCORE_DECIMALS: Final = 3


def _score(value: object) -> float:
    """A classifier score; anything but a finite number in [0, 1] is an outage."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        msg = "the image classifier returned an invalid score"
        raise ModerationUnavailableError(msg)
    score = float(value)
    if not math.isfinite(score) or not 0 <= score <= 1:
        msg = "the image classifier returned an invalid score"
        raise ModerationUnavailableError(msg)
    return score


class ImageLabelsRule(_BuiltinRule):
    """``image_labels``: classifier labels above their thresholds (``REVIEW`` or ``REJECT``)."""

    name: ClassVar[str] = "image_labels"
    version: ClassVar[str] = "1"
    kind: ClassVar[RuleKind] = "image"
    surfaces: ClassVar[frozenset[ContentSurface]] = frozenset(
        {ContentSurface.POST, ContentSurface.MESSAGE, ContentSurface.PROFILE}
    )

    def __init__(
        self,
        adapter: ImageModerationAdapter,
        thresholds: Mapping[str, ImageLabelThreshold],
    ) -> None:
        self._adapter = adapter
        self._thresholds = dict(thresholds)

    @classmethod
    def from_settings(cls, settings: Settings) -> ImageLabelsRule:
        moderation = settings.moderation
        return cls(
            load_image_adapter(moderation.image_adapter, settings), moderation.image_thresholds
        )

    async def _labels(self, subject: ImageSubject) -> Mapping[str, object]:
        try:
            labels = await self._adapter.classify(subject)
        except ModerationUnavailableError:
            raise
        except Exception as exc:
            logger.warning(
                "image_classifier_failed",
                adapter=self._adapter.name,
                error_type=type(exc).__name__,
            )
            msg = "the image classifier failed"
            raise ModerationUnavailableError(msg) from None
        if not isinstance(labels, Mapping):
            msg = "the image classifier returned no label mapping"
            raise ModerationUnavailableError(msg)
        return labels

    async def check(self, subject: ImageSubject) -> RuleFinding | None:
        labels = await self._labels(subject)
        best: tuple[tuple[int, float], str, float, ModerationVerdict] | None = None
        for label, threshold in self._thresholds.items():
            if label not in labels:
                continue
            score = _score(labels[label])
            if score >= threshold.reject:
                verdict = ModerationVerdict.REJECT
            elif score >= threshold.review:
                verdict = ModerationVerdict.REVIEW
            else:
                continue
            rank = (verdict.severity, score)
            if best is None or rank > best[0]:
                best = (rank, label, score, verdict)
        if best is None:
            return None
        _, label, score, verdict = best
        return _finding(
            type(self),
            verdict=verdict,
            code=f"image_{label}"[:64],
            category=ModerationCategory.INAPPROPRIATE,
            details={"label": label, "score": round(score, _SCORE_DECIMALS)},
        )


# --- Registry of the built-ins ----------------------------------------------------------------


def _blocked_terms(settings: Settings, adapter: ImageModerationAdapter) -> BlockedTermsRule:
    return BlockedTermsRule.from_settings(settings)


def _link_limit(settings: Settings, adapter: ImageModerationAdapter) -> LinkLimitRule:
    return LinkLimitRule.from_settings(settings)


def _coordinate_disclosure(
    settings: Settings, adapter: ImageModerationAdapter
) -> CoordinateDisclosureRule:
    return CoordinateDisclosureRule.from_settings(settings)


def _reserved_names(settings: Settings, adapter: ImageModerationAdapter) -> ReservedNamesRule:
    return ReservedNamesRule.from_settings(settings)


def _image_labels(settings: Settings, adapter: ImageModerationAdapter) -> ImageLabelsRule:
    return ImageLabelsRule(adapter, settings.moderation.image_thresholds)


BUILTIN_RULES: Final[Mapping[str, BuiltinFactory]] = MappingProxyType(
    {
        BlockedTermsRule.name: _blocked_terms,
        LinkLimitRule.name: _link_limit,
        CoordinateDisclosureRule.name: _coordinate_disclosure,
        ReservedNamesRule.name: _reserved_names,
        ImageLabelsRule.name: _image_labels,
    }
)
