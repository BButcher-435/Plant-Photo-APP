"""The built-in moderation rules (contract 7.1.4 and 15.3): hits, misses, bypasses and details."""

# Turkish test texts: the dotless i is a real letter.
# ruff: noqa: RUF001

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar

import pytest

from app.core.config import ImageLabelThreshold, ModerationSettings, Settings
from app.core.moderation import (
    ContentSurface,
    DisabledImageModeration,
    ImageSubject,
    MockImageModeration,
    ModerationCategory,
    ModerationUnavailableError,
    ModerationVerdict,
    RuleFinding,
    build_moderation_pipeline,
)
from app.core.moderation_rules import (
    BUILTIN_RULES,
    BlockedTermsRule,
    CoordinateDetector,
    CoordinateDisclosureRule,
    ImageLabelsRule,
    LinkLimitRule,
    ReservedNamesRule,
    TermList,
    _parse_confusables,
    find_link_hosts,
    fold_text,
    latin_confusables,
    load_blocked_terms,
    load_reserved_names,
)
from app.core.plugins import PluginLoadError
from tests.factories.moderation import image_subject, text_subject

ALL_SURFACES = tuple(ContentSurface)
# "CIRCUIF DESTEK" in Latin small capitals.
SMALL_CAPITALS_STAFF = "\u1d04\u026a\u0280\u1d04\u1d1c\u026a\u0493 \u1d05\u1d07s\u1d1b\u1d07\u1d0b"


def _settings(**moderation: Any) -> Settings:
    settings = Settings(_env_file=None)
    if not moderation:
        return settings
    section = ModerationSettings.model_validate({**settings.moderation.model_dump(), **moderation})
    return settings.model_copy(update={"moderation": section})


@pytest.fixture(scope="module")
def blocked() -> BlockedTermsRule:
    return BlockedTermsRule.from_settings(_settings())


@pytest.fixture(scope="module")
def reserved() -> ReservedNamesRule:
    return ReservedNamesRule.from_settings(_settings())


@pytest.fixture(scope="module")
def links() -> LinkLimitRule:
    return LinkLimitRule.from_settings(_settings(blocked_link_domains=["spam.example"]))


@pytest.fixture(scope="module")
def coordinates() -> CoordinateDisclosureRule:
    return CoordinateDisclosureRule.from_settings(_settings())


async def _check(
    rule: Any, text: str, surface: ContentSurface = ContentSurface.COMMENT
) -> RuleFinding | None:
    finding: RuleFinding | None = await rule.check(text_subject(text, surface=surface))
    return finding


# --- Matching normalisation -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "folded"),
    [
        ("IŞIK", "isik"),
        ("İstanbul", "istanbul"),
        ("ıhlamur", "ihlamur"),
        ("çğöşüâ ÇĞÖŞÜÂ", "cgosua cgosua"),
        ("ｆｕｌｌ", "full"),
        ("a\u200bb\u00adc\u2060d", "abcd"),
        ("\u0441\u043e\u0440", "cop"),
        ("e\u0301", "e"),
        ("١٢٣", "123"),
        # Default-ignorable characters that are not of category Cf.
        ("a\ufe00b\ufe0fc\u180bd\u180fe\u17b4f\u17b5g\U000e0100h\u2065i", "abcdefghi"),
        # Marks of combining class 0 (enclosing, Thai) and combining overlays.
        ("s\u20ddik\u0e31e\u0489r", "siker"),
        # Look-alike letters of other scripts, in either case.
        (SMALL_CAPITALS_STAFF, "circuif destek"),
        ("\u03f2ircuif \u0501estek", "circuif destek"),
        ("\u03c2ircuif", "circuif"),
        ("\u0391D\u039c\u0399\u039d", "admin"),
        ("\u0251dmin \ua731upport", "admin support"),
        ("f\u057dck \u13df\ua4e2", "fuck cs"),
        ("\u0406\u0456 \u04c0\u04cf", "ii il"),
        ("\u0397\u03b7", "hn"),
    ],
)
def test_fold_text(text: str, folded: str) -> None:
    assert fold_text(text) == folded


def test_the_confusables_table_maps_only_non_ascii_characters_to_latin_letters() -> None:
    table = latin_confusables()

    assert len(table) > 700
    assert all(codepoint >= 0x80 for codepoint in table)
    assert set(table.values()) <= set("abcdefghijklmnopqrstuvwxyz")
    # The letters of the Turkish alphabet are folded by their own rules.
    assert not set(map(ord, "çşğöüıİÇŞĞÖÜ")) & set(table)
    # Numbers keep their digit meaning (matching_form maps them to ASCII digits).
    assert not any(chr(codepoint).isdigit() for codepoint in table)


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("0430", "expected a code point and a letter"),
        ("0430 a b", "expected a code point and a letter"),
        ("0061 a", "invalid mapping"),
        ("0430 ab", "invalid mapping"),
        ("0430 A", "invalid mapping"),
        ("0430 a\n0430 a", "duplicate code point"),
    ],
)
def test_the_confusables_parser_rejects_malformed_entries(text: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        _parse_confusables(text)


# --- blocked_terms --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Bu ne biçim iş, siktir git",
        "SİKTİR",
        "SIKTIR",
        "orospu",
        "OROSPULUK yapma",
        "oroospuu",
        "orospu\u200b çocuğu",
        "oro\u00adspu",
        "s1kerim",
        "$ikerim",
        "şerefsiz",
        "SEREFSIZ",
        "amına koyayım",
        "AMINA KOYAYIM",
        "fuck",
        "Fuuuuck this",
        "f\u200bu\u200bc\u200bk",
        "ｆｕｃｋ",
        "\U0001d41f\U0001d42e\U0001d41c\U0001d424",
        "f\u0336u\u0336c\u0336k\u0336",
        "fuckingly bad",
        "you b1tch",
        "\u0430sshole",
        "kahpe!",
        "götveren",
        # Invisible characters that are not of category Cf split no word.
        "si\ufe00kerim",
        "si\ufe0fkerim",
        "si\u180bkerim",
        "si\u17b4kerim",
        "si\U000e0100kerim",
        "si\u20ddkerim",
        # Look-alike letters of other scripts.
        "f\u057dck",
        "\u0455\u0456k\u0435r\u0456m",
        "\ua731\u026a\u1d0b\u1d07\u0280\u026a\u1d0d",
        "\u0392\u0399TCH",
    ],
)
async def test_blocked_terms_hits(blocked: BlockedTermsRule, text: str) -> None:
    finding = await _check(blocked, text)

    assert finding is not None
    assert (finding.rule, finding.version, finding.verdict) == (
        "blocked_terms",
        "1",
        ModerationVerdict.REJECT,
    )
    assert (finding.code, finding.category) == ("blocked_terms", ModerationCategory.ABUSE)
    assert set(finding.details) == {"matches"}


@pytest.mark.parametrize(
    "text",
    [
        "Çok şık bir çiçek",
        "Silik bir fotoğraf ama güzel",
        "Bu sikke Bizans dönemine ait",
        "Got it, thanks",
        "Göt yazılmadı, Göl yazıldı",
        "A niggardly sum",
        "Scunthorpe and Penistone",
        "classic assessment of the class",
        "as a matter of fact",
        "Pustül değil, mantar",
        "Amina ile Spil Dağı'na çıktık",
        "Kevgir ve süzgeç mutfakta",
        "shiitake mantarı",
        "Yarak değil yaprak",
    ],
)
async def test_blocked_terms_misses(blocked: BlockedTermsRule, text: str) -> None:
    assert await _check(blocked, text) is None


async def test_blocked_terms_run_on_every_surface(blocked: BlockedTermsRule) -> None:
    assert blocked.surfaces == frozenset(ContentSurface)
    for surface in ALL_SURFACES:
        assert await _check(blocked, "siktir", surface) is not None


async def test_blocked_terms_count_matches_without_quoting_them(blocked: BlockedTermsRule) -> None:
    finding = await _check(blocked, "fuck you, siktir git, orospu")

    assert finding is not None
    assert finding.details == {"matches": 3}
    assert "fuck" not in repr(finding)


def test_term_syntax_rejects_short_stems_and_misplaced_stars() -> None:
    with pytest.raises(ValueError, match="at least 4 letters"):
        TermList.parse(["abc*"], source="test")
    with pytest.raises(ValueError, match="at least 4 letters"):
        TermList.parse(["aaabbb*"], source="test")
    with pytest.raises(ValueError, match="only end a word"):
        TermList.parse(["a*bcde"], source="test")
    with pytest.raises(ValueError, match="letters"):
        TermList.parse(["2689 !?"], source="test")


def test_term_syntax_contained_words() -> None:
    terms = TermList.parse(["*kelaynak*"], source="test")

    assert terms.count_matches("kelaynak") == 1
    assert terms.count_matches("MaviKelaynaklar uçuyor") == 1
    assert terms.count_matches("bir kelay naktır") == 0
    with pytest.raises(ValueError, match="at least 6 letters"):
        TermList.parse(["*kelay*"], source="test")
    for entry in ("*kelaynak", "*kelay nak*", "**", "*kel*aynak*", "*"):
        with pytest.raises(ValueError, match="'\\*'"):
            TermList.parse([entry], source="test")
    combined = terms + TermList.parse(["spil"], source="test")
    assert combined.count_matches("spil kelaynakları") == 2


def test_term_syntax_stems_and_phrases() -> None:
    terms = TermList.parse(["kelaynak*", "spil dağı", "mor çiçek*"], source="test")

    assert terms.count_matches("Kelaynaklar uçuyor") == 1
    assert terms.count_matches("SPİL DAĞI çok güzel") == 1
    assert terms.count_matches("spil ve dağı") == 0
    assert terms.count_matches("mor çiçekler açtı") == 1
    assert terms.count_matches("mor bir çiçek") == 0


def test_the_bundled_lists_are_curated() -> None:
    assert len(load_blocked_terms(path=None, extra=[])) >= 40
    assert len(load_reserved_names()) >= 9


async def test_extra_terms_and_a_replacement_file(tmp_path: Path) -> None:
    extra = BlockedTermsRule.from_settings(_settings(blocked_terms_extra=["istilacı*"]))
    assert await _check(extra, "İstilacılar geldi") is not None
    assert await _check(extra, "siktir") is not None

    replacement = tmp_path / "terms.txt"
    replacement.write_text("# yalnızca bu\nzararlı\n", encoding="utf-8")
    replaced = BlockedTermsRule.from_settings(_settings(blocked_terms_path=str(replacement)))
    assert await _check(replaced, "Bu zararlı bir söz") is not None
    assert await _check(replaced, "siktir") is None


def test_an_invalid_extra_term_fails_the_pipeline_build(tmp_path: Path) -> None:
    with pytest.raises(PluginLoadError, match="blocked_terms"):
        build_moderation_pipeline(_settings(blocked_terms_extra=["ab*"]))
    with pytest.raises(PluginLoadError, match="blocked_terms"):
        build_moderation_pipeline(_settings(blocked_terms_path=str(tmp_path / "missing.txt")))


# --- reserved_names -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "circuif_destek",
        "Adm1n",
        "Moderatör Ayşe",
        "MODERATOR",
        "Circuif Destek",
        "yönetici.ali",
        "official_account",
        "staff",
        "admin123",
        "c\u200bircuif",
        # The brand inside any token.
        "CircuifDestek",
        "circuifdestek",
        "CircuifSupport",
        "circuifofficial",
        "TheCircuifTeam",
        "resmi.circuif",
        # Default-ignorable characters that are not of category Cf.
        "Circ\ufe00uif Des\ufe00tek",
        "adm\u180bin",
        "adm\u17b4in",
        "adm\U000e0100in",
        # Look-alike letters of other scripts.
        "\u03f2ircuif \u0501estek",
        SMALL_CAPITALS_STAFF,
        "\u1d00\u1d05\u1d0d\u026a\u0274",
        "\u0251dmin",
        "\ua731upport",
        "\u0391D\u039c\u0399\u039d",
        "\u0405TAFF",
    ],
)
async def test_reserved_names_hits(reserved: ReservedNamesRule, text: str) -> None:
    finding = await _check(reserved, text, ContentSurface.IDENTITY)

    assert finding is not None
    assert (finding.rule, finding.code, finding.verdict) == (
        "reserved_names",
        "reserved_name",
        ModerationVerdict.REJECT,
    )
    assert (finding.category, dict(finding.details)) == (ModerationCategory.ABUSE, {})


@pytest.mark.parametrize(
    "text",
    [
        "administratorluk",
        "Resmiye",
        "Resmi Uzman",
        "uzman_botanikci",
        "expert",
        "Destekçi",
        "Ayşe Yılmaz",
        "Ιωάννης Παπαδόπουλος",
        "Сергей Иванов",
        "Արամ Պետրոսյան",
        "circu if",
    ],
)
async def test_reserved_names_misses(reserved: ReservedNamesRule, text: str) -> None:
    assert await _check(reserved, text, ContentSurface.IDENTITY) is None


def test_reserved_names_check_only_identities(reserved: ReservedNamesRule) -> None:
    assert reserved.surfaces == frozenset({ContentSurface.IDENTITY})


@pytest.mark.parametrize("invisible", ["\ufe00", "\ufe0f", "\u180b", "\u180f", "\U000e0100"])
async def test_every_builtin_text_rule_sees_through_invisible_characters(
    blocked: BlockedTermsRule,
    reserved: ReservedNamesRule,
    links: LinkLimitRule,
    coordinates: CoordinateDisclosureRule,
    invisible: str,
) -> None:
    term = f"si{invisible}kerim"
    name = f"Circ{invisible}uif Des{invisible}tek"
    pair = f"38.551{invisible}20, 27.401{invisible}30"
    urls = f"https{invisible}://a.example https://b.example https://c.example"

    assert await _check(blocked, term, ContentSurface.POST) is not None
    assert await _check(reserved, name, ContentSurface.IDENTITY) is not None
    finding = await _check(coordinates, pair, ContentSurface.OBSERVATION_NOTE)
    assert finding is not None
    assert finding.verdict is ModerationVerdict.REJECT
    too_many = await _check(links, urls, ContentSurface.POST)
    assert too_many is not None
    assert too_many.code == "too_many_links"


# --- link_limit -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "hosts"),
    [
        ("bkz. https://example.org/a?b=c", ["example.org"]),
        ("http://www.example.org ve www.other.net", ["www.example.org", "www.other.net"]),
        ("HTTPS://User:Pass@Example.ORG:8443/x", ["example.org"]),
        ("ｈｔｔｐｓ：／／example.org", ["example.org"]),
        ("ht\u200btps://example.org", ["example.org"]),
        ("https\ufe00://example.org", ["example.org"]),
        ("www\u180b.example\ufe0f.org", ["www.example.org"]),
        ("(www.example.org)", ["www.example.org"]),
        ("ftp://files.example.org/x", ["files.example.org"]),
        ("https://bücher.example/kitap", ["xn--bcher-kva.example"]),
        ("example.org", []),
        ("e-posta: ali@example.org", []),
        ("saat 12:30, oran 3:1", []),
        ("://example.org", []),
        ("http:// boşluk", []),
    ],
)
def test_link_hosts(text: str, hosts: list[str]) -> None:
    assert find_link_hosts(text) == hosts


@pytest.mark.parametrize(
    ("surface", "allowed"),
    [
        (ContentSurface.POST, 2),
        (ContentSurface.COMMENT, 1),
        (ContentSurface.MESSAGE, 3),
        (ContentSurface.PROFILE, 1),
        (ContentSurface.IDENTITY, 0),
        (ContentSurface.OBSERVATION_NOTE, 1),
    ],
)
async def test_link_limit_per_surface(
    links: LinkLimitRule, surface: ContentSurface, allowed: int
) -> None:
    within = " ".join(f"https://site{index}.example" for index in range(allowed))
    over = " ".join(f"https://site{index}.example" for index in range(allowed + 1))

    assert await _check(links, within or "metin", surface) is None
    finding = await _check(links, over, surface)
    assert finding is not None
    assert (finding.code, finding.verdict, finding.category) == (
        "too_many_links",
        ModerationVerdict.REJECT,
        ModerationCategory.SPAM,
    )
    assert finding.details == {"links": allowed + 1, "max": allowed}


@pytest.mark.parametrize(
    "text",
    [
        "https://spam.example/x",
        "www.spam.example",
        "https://deep.sub.spam.example/path",
        "HTTPS://SPAM.EXAMPLE",
    ],
)
async def test_blocked_link_domains_and_subdomains(links: LinkLimitRule, text: str) -> None:
    finding = await _check(links, text, ContentSurface.MESSAGE)

    assert finding is not None
    assert finding.code == "blocked_link"
    assert finding.details == {"links": 1, "max": 3}


async def test_hosts_that_only_end_like_a_blocked_domain_pass(links: LinkLimitRule) -> None:
    assert await _check(links, "https://notspam.example", ContentSurface.MESSAGE) is None


# --- coordinate_disclosure ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("38.55120, 27.40130 - kayanın arkasında", "decimal"),
        ("38,55120 27,40130", "decimal"),
        ("38,55120, 27,40130", "decimal"),
        ("38.5512,27.4013", "decimal"),
        ("konum: -38.5512 / 147.4013", "decimal"),
        ("27.40130 38.55120", "decimal"),
        ("38.5512° K, 27.4013° D", "decimal"),
        ("38.5512 N 27.4013 E", "decimal"),
        ("３８.５５１２０, ２７.４０１３０", "decimal"),
        ("38.55\u200b120, 27.4\u00ad0130", "decimal"),
        ("٣٨.٥٥١٢٠, ٢٧.٤٠١٣٠", "decimal"),
        ("38°33'04\"N 27°24'05\"E", "dms"),
        ("38°33'04\"K 27°24'05\"D", "dms"),
        ("38° 33' 04\" G, 27° 24' 05\" B", "dms"),
        ("N 38°33′04″ E 27°24′05″", "dms"),
        ("Kuzey 38°33'04\" Doğu 27°24'05\"", "dms"),
        ("38°33.07'N 27°24.08'E", "dms"),
        ("geo:38.5512,27.4013", "geo_uri"),
        ("GEO: 38,27", "geo_uri"),
        ("https://www.google.com/maps/@38.5512,27.4013,15z", "map_link"),
        ("https://maps.google.com/?q=38.5512,27.4013", "map_link"),
        ("https://maps.apple.com/?ll=38.55,27.40", "map_link"),
        ("https://maps.example/?q=38.5512%2C27.4013", "map_link"),
        ("https://www.openstreetmap.org/?mlat=38.5512&mlon=27.4013", "map_link"),
        ("https://www.openstreetmap.org/#map=15/38.5512/27.4013", "map_link"),
        # Dashes, bars, colons, connectors and labels between the numbers.
        ("Yer: 38.55120 - 27.40130", "decimal"),
        ("38.55120-27.40130", "decimal"),
        ("38.55120 \u2013 27.40130", "decimal"),
        ("38.55120 \u2014 27.40130", "decimal"),
        ("38.55120 \u2212 27.40130", "decimal"),
        ("38.55120 ve 27.40130", "decimal"),
        ("38.55120 and 27.40130", "decimal"),
        ("38.55120 ile 27.40130", "decimal"),
        ("enlem 38.55120 boylam 27.40130", "decimal"),
        ("Enlem: 38,55120 Boylam: 27,40130", "decimal"),
        ("lat 38.5512 lon 27.4013", "decimal"),
        ("lat: 38.5512, lng: 27.4013", "decimal"),
        ("Latitude: 38.5512° N, Longitude: 27.4013° E", "decimal"),
        ("lat=38.5512&lon=27.4013", "decimal"),
        ("38.55120 | 27.40130", "decimal"),
        ("38.55120:27.40130", "decimal"),
        ("38.5512 : 27.4013", "decimal"),
        ("(38.5512 ~ 27.4013)", "decimal"),
        # Degree-minute(-second) values without unit symbols but with hemispheres.
        ("38 33 04 N 27 24 05 E", "dms"),
        ("38 33 04 K, 27 24 05 D", "dms"),
        ("N 38 33 04 E 27 24 05", "dms"),
        ("38 33.068 N 27 24.083 E", "dms"),
        ("38:33:04 Kuzey - 27:24:05 Doğu", "dms"),
        # Default-ignorable characters inside both numbers of the pair.
        ("38.551\ufe0020, 27.401\ufe0030 kayanın arkasında", "decimal"),
        ("38.5\u180b5120, 27.4\u180b0130", "decimal"),
        ("38.55\U000e0100120, 27.40\U000e0100130", "decimal"),
    ],
)
async def test_coordinate_disclosures(
    coordinates: CoordinateDisclosureRule, text: str, kind: str
) -> None:
    finding = await _check(coordinates, text, ContentSurface.POST)

    assert finding is not None
    assert finding.details == {"kind": kind}
    assert (finding.code, finding.category) == (
        "coordinate_disclosure",
        ModerationCategory.SENSITIVE_LOCATION,
    )


@pytest.mark.parametrize(
    "text",
    [
        "12.05.2024 tarihinde saat 12:30'da",
        "2024-05-12T09:30:00",
        "Fiyatı 1.250,00 TL, indirimli 999,9999 değil",
        "Sürüm 1.2.3 ve 10.0.4567.1 yayında",
        "pi 3.14159 sayısı",
        "Yükseklik 1043.7000 m",
        "Sıcaklık 23,4567 derece, nem 45,6789 oran",
        "38.5, 27.4",
        "IP 192.168.1.10",
        "Telefon 0532 123 45 67",
        "100.12345, 200.12345",
        "38°C ve 27°C arası",
        "Saat 10 o'clock",
        "ana@38,27 posta kutusu",
        # The wider separators stay quiet on ordinary numbers.
        "12.05.2024 - 13.05.2024",
        "Fiyat 12,50 TL - 13,75 TL",
        "v1.2.3 - v1.2.4",
        "Saat 12:30 - 13:45",
        "3.5 kg ve 4.2 kg",
        "38.5 - 27.4",
        "1,5 ve 2,5 metre",
        "Oda 12 30 b blok",
        "10:30 da buluşalım, 11:45 de dönelim",
        "2024 yılında 38 tür ve 27 cins",
        "Saat 12 30 N 13 45",
        "38 33 04 N 39 24 05 N",
    ],
)
async def test_no_false_coordinate_positives(
    coordinates: CoordinateDisclosureRule, text: str
) -> None:
    assert await _check(coordinates, text, ContentSurface.POST) is None


@pytest.mark.parametrize(
    ("surface", "verdict"),
    [
        (ContentSurface.POST, ModerationVerdict.REVIEW),
        (ContentSurface.COMMENT, ModerationVerdict.REVIEW),
        (ContentSurface.PROFILE, ModerationVerdict.REJECT),
        (ContentSurface.IDENTITY, ModerationVerdict.REJECT),
        (ContentSurface.OBSERVATION_NOTE, ModerationVerdict.REJECT),
    ],
)
async def test_coordinate_verdict_per_surface(
    coordinates: CoordinateDisclosureRule, surface: ContentSurface, verdict: ModerationVerdict
) -> None:
    finding = await _check(coordinates, "38.55120, 27.40130", surface)

    assert finding is not None
    assert finding.verdict is verdict


def test_coordinates_are_not_checked_in_messages(coordinates: CoordinateDisclosureRule) -> None:
    assert ContentSurface.MESSAGE not in coordinates.surfaces


def test_min_decimals_is_configurable() -> None:
    assert CoordinateDetector(2).find("38.55, 27.40") == "decimal"
    assert CoordinateDetector(6).find("38.55120, 27.40130") is None


async def test_coordinate_details_never_quote_numbers(
    coordinates: CoordinateDisclosureRule,
) -> None:
    finding = await _check(coordinates, "38.55120, 27.40130", ContentSurface.POST)

    assert finding is not None
    assert "38" not in repr(finding.details)
    assert "27" not in repr(finding.details)


# --- image_labels ---------------------------------------------------------------------------

THRESHOLDS = {
    "nsfw": ImageLabelThreshold(review=0.6, reject=0.9),
    "violence": ImageLabelThreshold(review=0.7, reject=0.95),
}


def _image(sha256: str = "a" * 64, surface: ContentSurface = ContentSurface.POST) -> ImageSubject:
    return image_subject(surface=surface, sha256=sha256)


@pytest.mark.parametrize(
    ("labels", "verdict", "code", "score"),
    [
        ({"nsfw": 0.95}, ModerationVerdict.REJECT, "image_nsfw", 0.95),
        ({"nsfw": 0.9}, ModerationVerdict.REJECT, "image_nsfw", 0.9),
        ({"nsfw": 0.61234}, ModerationVerdict.REVIEW, "image_nsfw", 0.612),
        ({"violence": 0.8, "nsfw": 0.65}, ModerationVerdict.REVIEW, "image_violence", 0.8),
        ({"nsfw": 0.7, "violence": 0.99}, ModerationVerdict.REJECT, "image_violence", 0.99),
    ],
)
async def test_image_labels_over_thresholds(
    labels: dict[str, float], verdict: ModerationVerdict, code: str, score: float
) -> None:
    rule = ImageLabelsRule(MockImageModeration({"a" * 64: labels}), THRESHOLDS)

    finding = await rule.check(_image())

    assert finding is not None
    assert (finding.rule, finding.verdict, finding.code) == ("image_labels", verdict, code)
    assert finding.category is ModerationCategory.INAPPROPRIATE
    assert finding.details == {"label": code.removeprefix("image_"), "score": score}


@pytest.mark.parametrize(
    "labels", [{}, {"nsfw": 0.59}, {"violence": 0.69}, {"weapon": 1.0}, {"nsfw": 0.0}]
)
async def test_image_labels_below_thresholds_or_unknown_pass(labels: dict[str, float]) -> None:
    rule = ImageLabelsRule(MockImageModeration({"a" * 64: labels}), THRESHOLDS)

    assert await rule.check(_image()) is None


async def test_the_none_adapter_passes_every_image() -> None:
    rule = ImageLabelsRule(DisabledImageModeration(), THRESHOLDS)

    assert await rule.check(_image()) is None


class _Classifier:
    name: ClassVar[str] = "test_classifier"
    version: ClassVar[str] = "1"

    def __init__(self, result: object) -> None:
        self._result = result

    async def classify(self, subject: ImageSubject) -> Mapping[str, float]:
        if isinstance(self._result, Exception):
            raise self._result
        return self._result  # type: ignore[return-value]


@pytest.mark.parametrize(
    "result",
    [
        RuntimeError("connection reset by https://classifier.internal"),
        ModerationUnavailableError("classifier down", status_code=503),
        {"nsfw": 1.5},
        {"nsfw": float("nan")},
        {"nsfw": "high"},
        {"nsfw": True},
        ["nsfw"],
    ],
)
async def test_a_failing_or_misbehaving_classifier_is_unavailable(result: object) -> None:
    rule = ImageLabelsRule(_Classifier(result), THRESHOLDS)

    with pytest.raises(ModerationUnavailableError) as caught:
        await rule.check(_image())
    assert "classifier.internal" not in caught.value.safe_text


def test_image_labels_surfaces() -> None:
    assert ImageLabelsRule.surfaces == frozenset(
        {ContentSurface.POST, ContentSurface.MESSAGE, ContentSurface.PROFILE}
    )


async def test_image_labels_from_settings_use_the_mock_adapter() -> None:
    settings = _settings(image_adapter="mock", mock_image_labels={"b" * 64: {"violence": 0.96}})
    rule = ImageLabelsRule.from_settings(settings)

    finding = await rule.check(_image("b" * 64, ContentSurface.MESSAGE))

    assert finding is not None
    assert finding.verdict is ModerationVerdict.REJECT


# --- Wiring ---------------------------------------------------------------------------------


def test_the_defaults_name_every_builtin_rule() -> None:
    moderation = ModerationSettings()

    assert moderation.text_rules == [
        "blocked_terms",
        "link_limit",
        "coordinate_disclosure",
        "reserved_names",
    ]
    assert moderation.image_rules == ["image_labels"]
    assert set(BUILTIN_RULES) == {*moderation.text_rules, *moderation.image_rules}


def test_the_default_pipeline_registers_the_builtins_in_order() -> None:
    pipeline = build_moderation_pipeline(_settings())

    assert pipeline.registry.names == (
        "blocked_terms",
        "link_limit",
        "coordinate_disclosure",
        "reserved_names",
        "image_labels",
    )
    assert [rule.name for rule in pipeline.registry.text_rules_for(ContentSurface.MESSAGE)] == [
        "blocked_terms",
        "link_limit",
    ]
    assert [rule.name for rule in pipeline.registry.image_rules_for(ContentSurface.COMMENT)] == []


@pytest.mark.parametrize(
    "path",
    [
        "app.core.moderation_rules:BlockedTermsRule",
        "app.core.moderation_rules:LinkLimitRule",
        "app.core.moderation_rules:CoordinateDisclosureRule",
        "app.core.moderation_rules:ReservedNamesRule",
    ],
)
def test_the_text_rules_load_by_import_path(path: str) -> None:
    pipeline = build_moderation_pipeline(_settings(text_rules=[path], image_rules=[]))

    assert len(pipeline.registry.names) == 1


def test_the_image_rule_loads_by_import_path() -> None:
    pipeline = build_moderation_pipeline(
        _settings(text_rules=[], image_rules=["app.core.moderation_rules:ImageLabelsRule"])
    )

    assert pipeline.registry.names == ("image_labels",)


async def test_the_first_reject_stops_the_default_text_run() -> None:
    pipeline = build_moderation_pipeline(_settings())

    decision = await pipeline.moderate_text(
        text_subject("siktir https://a.example https://b.example https://c.example")
    )

    assert decision.verdict is ModerationVerdict.REJECT
    assert [finding.rule for finding in decision.findings] == ["blocked_terms"]


async def test_a_clean_text_passes_every_default_rule() -> None:
    pipeline = build_moderation_pipeline(_settings())

    for surface in ALL_SURFACES:
        decision = await pipeline.moderate_text(
            text_subject("Spil Dağı'nda sabah sisi, anemonlar açmış.", surface=surface)
        )
        assert decision.verdict is ModerationVerdict.ALLOW
