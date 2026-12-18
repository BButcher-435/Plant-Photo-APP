"""The literal demo world of the seed: Turkish nature content, users, posts and contests.

Everything here is plain data (frozen dataclasses); :mod:`app.seed.runner`
creates it through the API. Texts are Turkish (NFC) and pass the built-in
content moderation, except the one note that is meant to be held for review
(:data:`HELD_NOTE_KEY`: it shares a map link with coordinates).

Dates are either absolute (historical contests and their observations, in
2025 and 2026) or relative to the ANCHOR (a :class:`~datetime.timedelta`),
the minute the anchor account was created (:mod:`app.seed.clock`).

Locations. :data:`RAW_POINTS` lists every raw observation point. The world
publishes none of them: sensitive species are always generalised, and the
other observations ask for a generalised (or hidden) location, so privacy
tests can check every response and every Redis value against all raw points
(:func:`tests.privacy.assert_no_raw_location`). Each point lies at least
0.006 degrees from the centre of its resolution-6 cell and 0.002 degrees from
its resolution-7 cell in both axes, and no published cell centre of any point
(resolutions 4 to 7) is within 0.0009 degrees of any raw coordinate (unit
tested). Habitat boxes are approximate ranges for the demo, not survey data.
"""

# Turkish texts: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001, RUF003, E501

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Final, Literal

__all__ = [
    "ANCHOR_USER",
    "ANNOUNCEMENTS",
    "BLOCKS",
    "BOOKMARKS",
    "CAPTIONS",
    "COMMENTS",
    "CONTESTS",
    "CONVERSATIONS",
    "EVENTS",
    "FOLLOWS",
    "HELD_NOTE_KEY",
    "LIKES",
    "MANISA_REGION",
    "OBSERVATIONS",
    "PENDING_FOLLOWS",
    "POSTS",
    "PRIZE_BADGES",
    "RAW_POINTS",
    "REPORTS",
    "SPAM_COMMENT_KEY",
    "SPECIES",
    "SPECIES_BOOKMARKS",
    "TICKETS",
    "TURKEY_TIME",
    "USERS",
    "VISIBILITY_CHANGES",
    "SeedAnnouncement",
    "SeedBadge",
    "SeedComment",
    "SeedContentReport",
    "SeedContest",
    "SeedConversation",
    "SeedEvent",
    "SeedMessage",
    "SeedObservation",
    "SeedPhoto",
    "SeedPost",
    "SeedSpecies",
    "SeedTicket",
    "SeedUser",
    "When",
    "observation",
    "post_target",
    "share_target",
    "species",
    "user",
]

TURKEY_TIME: Final = timezone(timedelta(hours=3), "+03")

# An absolute moment, or an offset from the ANCHOR (app.seed.clock).
When = datetime | timedelta

Box = tuple[float, float, float, float]  # lon_min, lat_min, lon_max, lat_max


def _at(year: int, month: int, day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=TURKEY_TIME)


def _rel(days: int, hours: int = 0) -> timedelta:
    return timedelta(days=days, hours=hours)


# --- Species -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SeedSpecies:
    """An encyclopedia entry; ``box`` is its approximate range, stored as a MULTIPOLYGON."""

    scientific_name: str
    common_name_tr: str
    common_name_en: str
    category_code: str
    box: Box
    rarity: float
    description: str
    is_endemic: bool = False
    is_protected: bool = False
    active_months: tuple[int, ...] | None = None
    endemic_region: str | None = None
    external_refs: Mapping[str, str | int] = field(default_factory=dict)

    @property
    def is_location_sensitive(self) -> bool:
        """The database rule without an IUCN status: endemic or protected."""
        return self.is_endemic or self.is_protected

    @property
    def habitat_wkt(self) -> str:
        lon_min, lat_min, lon_max, lat_max = self.box
        ring = (
            f"{lon_min} {lat_min}, {lon_max} {lat_min}, {lon_max} {lat_max}, "
            f"{lon_min} {lat_max}, {lon_min} {lat_min}"
        )
        return f"MULTIPOLYGON((({ring})))"

    def contains(self, latitude: float, longitude: float) -> bool:
        lon_min, lat_min, lon_max, lat_max = self.box
        return lon_min < longitude < lon_max and lat_min < latitude < lat_max

    def in_season(self, month: int) -> bool:
        return self.active_months is None or month in self.active_months


SPECIES: Final[tuple[SeedSpecies, ...]] = (
    SeedSpecies(
        "Anemone coronaria",
        "Anemon lalesi",
        "Poppy anemone",
        "flower",
        (27.20, 38.45, 27.80, 38.80),
        0.8,
        "Spil Dağı'nın ilkbahar simgesi; kırmızı, mor ve beyaz çiçekli yumrulu bir bitki.",
        is_endemic=True,
        active_months=(2, 3, 4, 5),
        endemic_region="Manisa, Spil Dağı",
        external_refs=MappingProxyType({"gbif_key": 3033830}),
    ),
    SeedSpecies(
        "Crocus ancyrensis",
        "Ankara çiğdemi",
        "Ankara crocus",
        "flower",
        (32.30, 39.60, 33.40, 40.30),
        0.6,
        "Kar erirken açan turuncu-sarı çiğdem; İç Anadolu bozkırlarına özgü.",
        is_endemic=True,
        active_months=(2, 3, 4),
        endemic_region="Ankara",
    ),
    SeedSpecies(
        "Centaurea tchihatcheffii",
        "Yanardöner",
        "Tchihatcheff's knapweed",
        "flower",
        (32.70, 39.70, 32.90, 39.85),
        0.9,
        "Gölbaşı'na özgü, rüzgârda renk değiştiriyormuş gibi görünen kırmızı çiçekli tür.",
        is_endemic=True,
        is_protected=True,
        active_months=(4, 5, 6),
        endemic_region="Ankara, Gölbaşı",
    ),
    SeedSpecies(
        "Origanum onites",
        "İzmir kekiği",
        "Pot marjoram",
        "plant",
        (26.00, 36.50, 30.00, 39.50),
        0.1,
        "Ege'nin kayalık yamaçlarında yetişen güçlü kokulu kekik.",
        active_months=(5, 6, 7, 8),
    ),
    SeedSpecies(
        "Liquidambar orientalis",
        "Anadolu sığlası",
        "Oriental sweetgum",
        "tree",
        (28.40, 36.80, 28.90, 37.10),
        0.7,
        "Köyceğiz çevresindeki sulak ovalarda kalan relikt ağaç türü.",
        is_endemic=True,
        is_protected=True,
        endemic_region="Muğla, Köyceğiz",
    ),
    SeedSpecies(
        "Abies nordmanniana subsp. equi-trojani",
        "Kazdağı göknarı",
        "Trojan fir",
        "tree",
        (26.70, 39.55, 27.15, 39.85),
        0.7,
        "Kaz Dağları'nın yüksek kesimlerinde orman kuran endemik göknar.",
        is_endemic=True,
        endemic_region="Kaz Dağları",
    ),
    SeedSpecies(
        "Pinus brutia",
        "Kızılçam",
        "Turkish pine",
        "tree",
        (26.00, 36.00, 33.00, 40.50),
        0.05,
        "Ege ve Akdeniz kıyılarının en yaygın çamı.",
    ),
    SeedSpecies(
        "Platanus orientalis",
        "Doğu çınarı",
        "Oriental plane",
        "tree",
        (26.00, 36.00, 44.50, 42.00),
        0.1,
        "Köy meydanlarının ve dere kenarlarının asırlık gölge ağacı.",
    ),
    SeedSpecies(
        "Alburnus tarichi",
        "İnci kefali",
        "Pearl mullet",
        "animal",
        (42.30, 38.30, 43.70, 39.20),
        0.7,
        "Van Gölü'nün sodalı suyuna uyum sağlamış, ilkbaharda derelere göç eden balık.",
        is_endemic=True,
        active_months=(4, 5, 6, 7),
        endemic_region="Van Gölü havzası",
    ),
    SeedSpecies(
        "Geronticus eremita",
        "Kelaynak",
        "Northern bald ibis",
        "animal",
        (37.90, 36.95, 38.10, 37.15),
        0.95,
        "Birecik kayalıklarında üreyen, nesli tehlike altındaki kel başlı ibis.",
        is_protected=True,
        active_months=(2, 3, 4, 5, 6, 7, 8),
    ),
    SeedSpecies(
        "Phoenicopterus roseus",
        "Büyük flamingo",
        "Greater flamingo",
        "animal",
        (26.75, 38.45, 27.05, 38.70),
        0.3,
        "Gediz Deltası'nın tuzlalarında binlerce bireylik koloniler kuran pembe kuş.",
    ),
    SeedSpecies(
        "Caretta caretta",
        "İribaş deniz kaplumbağası",
        "Loggerhead sea turtle",
        "animal",
        (28.55, 36.75, 28.70, 36.85),
        0.8,
        "Dalyan kumsalına yumurtlamaya gelen koruma altındaki deniz kaplumbağası.",
        is_protected=True,
        active_months=(5, 6, 7, 8, 9),
    ),
    SeedSpecies(
        "Vulpes vulpes",
        "Kızıl tilki",
        "Red fox",
        "animal",
        (26.00, 36.00, 44.80, 42.10),
        0.05,
        "Ormandan şehir kenarına kadar her yerde rastlanan uyumlu bir yırtıcı.",
    ),
    SeedSpecies(
        "Parnassius apollo",
        "Apollo kelebeği",
        "Apollo",
        "insect",
        (30.00, 37.00, 44.00, 41.50),
        0.6,
        "Yüksek dağ çayırlarının kırmızı benekli, koruma altındaki büyük kelebeği.",
        is_protected=True,
        active_months=(6, 7, 8),
    ),
    SeedSpecies(
        "Coccinella septempunctata",
        "Yedi noktalı uğur böceği",
        "Seven-spot ladybird",
        "insect",
        (26.00, 36.00, 44.80, 42.10),
        0.05,
        "Bahçelerin yaprak biti avcısı, yedi siyah noktalı kırmızı böcek.",
        active_months=(4, 5, 6, 7, 8, 9),
    ),
    SeedSpecies(
        "Jet",
        "Oltu taşı",
        "Jet",
        "rock",
        (41.80, 40.40, 42.20, 40.70),
        0.5,
        "Erzurum Oltu'da çıkarılan, tespih ve takıda kullanılan siyah fosil kömür.",
    ),
    SeedSpecies(
        "Sepiolite",
        "Lületaşı",
        "Meerschaum",
        "rock",
        (30.30, 39.60, 31.00, 40.00),
        0.4,
        "Eskişehir yöresinde çıkarılan, oyulabilen hafif beyaz mineral.",
    ),
    SeedSpecies(
        "Travertine",
        "Traverten",
        "Travertine",
        "rock",
        (29.05, 37.85, 29.20, 37.97),
        0.2,
        "Kalsiyum karbonatlı termal suların bıraktığı beyaz teraslar.",
    ),
    SeedSpecies(
        "Mount Sipylus",
        "Spil Dağı",
        "Mount Sipylus",
        "mountain",
        (27.30, 38.50, 27.55, 38.65),
        0.1,
        "Manisa'nın güneyinde yükselen, milli park olan efsaneler dağı.",
    ),
    SeedSpecies(
        "Mount Ararat",
        "Ağrı Dağı",
        "Mount Ararat",
        "mountain",
        (44.10, 39.55, 44.50, 39.85),
        0.3,
        "Türkiye'nin en yüksek dağı, sönmüş bir volkan.",
    ),
    SeedSpecies(
        "Mount Erciyes",
        "Erciyes Dağı",
        "Mount Erciyes",
        "mountain",
        (35.35, 38.45, 35.60, 38.65),
        0.2,
        "Kayseri'nin karlı volkanik zirvesi.",
    ),
)


# --- Users -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SeedUser:
    """A demo account (password: the seed's shared development password)."""

    key: str
    email: str
    username: str
    display_name: str
    bio: str
    location_label: str
    role: Literal["user", "expert", "moderator"] = "user"
    specialties: tuple[str, ...] = ()
    settings: Mapping[str, str | bool] = field(default_factory=dict)
    # Frozen as the very last step of the seed (its content exists first).
    frozen: bool = False


ANCHOR_USER: Final = "ayse"

USERS: Final[tuple[SeedUser, ...]] = (
    SeedUser(
        "ayse",
        "ayse.yilmaz@example.org",
        "ayse.doga",
        "Ayşe Yılmaz",
        "Manisalı doğa gözlemcisi. Spil Dağı'nın endemik çiçeklerini belgeliyorum.",
        "Manisa",
        settings=MappingProxyType({"profile_visibility": "public", "location_precision": "exact"}),
    ),
    SeedUser(
        "mehmet",
        "mehmet.demir@example.org",
        "mehmet.kus",
        "Mehmet Demir",
        "Kuş gözlemcisi; Gediz Deltası ve Birecik düzenli rotalarım.",
        "İzmir",
        settings=MappingProxyType({"location_precision": "generalized"}),
    ),
    SeedUser(
        "elif",
        "elif.kaya@example.org",
        "elif.botanik",
        "Elif Kaya",
        "Botanikçi; çiçekli bitkiler ve tıbbi bitkiler üzerine çalışıyorum.",
        "İzmir",
        role="expert",
        specialties=("flower", "plant"),
    ),
    SeedUser(
        "can",
        "can.ozturk@example.org",
        "can.jeoloji",
        "Can Öztürk",
        "Jeoloji mühendisi. Kayaçlar, mineraller ve dağlar.",
        "Erzurum",
        settings=MappingProxyType({"location_precision": "hidden"}),
    ),
    SeedUser(
        "zeynep",
        "zeynep.arslan@example.org",
        "zeynep.kelebek",
        "Zeynep Arslan",
        "Kelebek fotoğrafçısı; gözlemlerimi yalnızca takipçilerimle paylaşıyorum.",
        "Ankara",
        settings=MappingProxyType(
            {"profile_visibility": "private", "show_journal_publicly": False}
        ),
    ),
    SeedUser(
        "selin",
        "selin.aydin@example.org",
        "selin.gezgin",
        "Selin Aydın",
        "Gezgin ve amatör doğa fotoğrafçısı.",
        "İstanbul",
        settings=MappingProxyType({"show_in_leaderboards": False, "messages_from": "nobody"}),
    ),
    SeedUser(
        "deniz",
        "deniz.sahin@example.org",
        "deniz.sahin",
        "Deniz Şahin",
        "Topluluk moderatörü; bildirimleri ve destek taleplerini yanıtlıyorum.",
        "Manisa",
        role="moderator",
    ),
    SeedUser(
        "burak",
        "burak.celik@example.org",
        "burak.yolcu",
        "Burak Çelik",
        "Yolculuk ve kamp tutkunu.",
        "Denizli",
        frozen=True,
    ),
)


# --- Observations ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SeedObservation:
    """A photo submitted through ``POST /observations`` and what verification must decide.

    ``location_visibility`` None asks for the owner's default
    (``location_precision``). ``photo_of`` reuses the exact bytes of another
    observation's photo (a copy the duplicate check rejects). ``approved_by``
    is the expert who approves it from the review queue.
    """

    key: str
    owner: str
    species: str
    latitude: float
    longitude: float
    observed: When
    expected: Literal["verified", "expert_review", "rejected"] = "verified"
    visibility: Literal["public", "followers", "private"] = "public"
    location_visibility: Literal["exact", "generalized", "hidden"] | None = "generalized"
    note: str | None = None
    photo_of: str | None = None
    approved_by: str | None = None

    @property
    def point(self) -> tuple[float, float]:
        return (self.latitude, self.longitude)


# Submission order matters: Ayşe's Manisa Anemone is scored before Elif's (the
# tie-break of the contest), and Ayşe's Kızılçam is verified before Selin's copy.
OBSERVATIONS: Final[tuple[SeedObservation, ...]] = (
    # Ayşe (Manisa): twelve species, one switched to followers-only later.
    SeedObservation(
        "a_anemone",
        "ayse",
        "Anemone coronaria",
        38.5560,
        27.4150,
        _at(2026, 4, 8, 9, 40),
        note="Kayalık yamaçta beş altı bireylik küçük bir grup.",
    ),
    SeedObservation(
        "a_platanus", "ayse", "Platanus orientalis", 38.6128, 27.4254, _at(2025, 4, 20, 11, 5)
    ),
    SeedObservation("a_pinus", "ayse", "Pinus brutia", 38.5039, 27.3687, _rel(-6, 2)),
    SeedObservation(
        "a_spil",
        "ayse",
        "Mount Sipylus",
        38.5651,
        27.4476,
        _rel(-2, 1),
        note="Zirve yolundan Manisa ovasına bakış.",
    ),
    SeedObservation(
        "a_origanum", "ayse", "Origanum onites", 38.4789, 27.1313, _at(2026, 6, 15, 8, 20)
    ),
    SeedObservation(
        "a_flamingo", "ayse", "Phoenicopterus roseus", 38.5300, 26.8800, _at(2026, 3, 10, 7, 45)
    ),
    SeedObservation("a_fox", "ayse", "Vulpes vulpes", 38.6589, 27.3300, _at(2025, 11, 2, 17, 30)),
    SeedObservation(
        "a_ladybird",
        "ayse",
        "Coccinella septempunctata",
        38.4689,
        27.1987,
        _at(2026, 5, 20, 12, 10),
    ),
    SeedObservation(
        "a_crocus", "ayse", "Crocus ancyrensis", 39.8755, 32.8535, _at(2026, 3, 15, 10, 0)
    ),
    SeedObservation(
        "a_travertine", "ayse", "Travertine", 37.9178, 29.1174, _at(2025, 8, 10, 18, 15)
    ),
    SeedObservation(
        "a_liquidambar", "ayse", "Liquidambar orientalis", 36.9522, 28.6774, _at(2025, 10, 5, 9, 0)
    ),
    SeedObservation(
        "a_caretta",
        "ayse",
        "Caretta caretta",
        36.7878,
        28.6274,
        _at(2025, 7, 14, 6, 30),
        note="Gün doğarken denize ulaşan yavru izleri.",
    ),
    # Mehmet (birder, İzmir): the BiyoBlitz 2025 winner.
    SeedObservation(
        "m_flamingo",
        "mehmet",
        "Phoenicopterus roseus",
        38.5900,
        26.9300,
        _at(2025, 4, 21, 7, 10),
        location_visibility=None,
    ),
    SeedObservation(
        "m_fox",
        "mehmet",
        "Vulpes vulpes",
        38.4300,
        27.2500,
        _at(2025, 4, 23, 19, 40),
        location_visibility=None,
    ),
    SeedObservation(
        "m_ladybird",
        "mehmet",
        "Coccinella septempunctata",
        38.4556,
        27.1187,
        _at(2025, 4, 25, 13, 0),
        location_visibility=None,
    ),
    SeedObservation(
        "m_ibis",
        "mehmet",
        "Geronticus eremita",
        37.0289,
        37.9913,
        _at(2026, 5, 12, 8, 0),
        location_visibility=None,
        note="Üreme kolonisinden dönen iki birey.",
    ),
    SeedObservation(
        "m_platanus",
        "mehmet",
        "Platanus orientalis",
        38.4178,
        27.1474,
        _rel(-4, 3),
        location_visibility=None,
    ),
    SeedObservation(
        "m_tarichi",
        "mehmet",
        "Alburnus tarichi",
        38.6211,
        43.0187,
        _at(2026, 5, 30, 10, 30),
        location_visibility=None,
    ),
    # Elif (expert for flowers and plants): second in the Manisa contest.
    SeedObservation(
        "e_anemone", "elif", "Anemone coronaria", 38.5409, 27.3887, _at(2026, 4, 10, 10, 15)
    ),
    SeedObservation(
        "e_centaurea", "elif", "Centaurea tchihatcheffii", 39.7822, 32.7974, _at(2026, 5, 18, 11, 0)
    ),
    SeedObservation(
        "e_abies", "elif", "Abies nordmanniana subsp. equi-trojani", 39.7000, 26.9000, _rel(-5, 4)
    ),
    SeedObservation(
        "e_origanum", "elif", "Origanum onites", 38.3000, 27.5000, _at(2026, 7, 2, 9, 30)
    ),
    # Can (geology, Erzurum): leads the active Kayaç & Mineral Avı.
    SeedObservation("c_erciyes", "can", "Mount Erciyes", 38.5289, 35.4600, _rel(-3, 5)),
    SeedObservation(
        "c_jet",
        "can",
        "Jet",
        40.5500,
        41.9900,
        _rel(-2, 4),
        location_visibility=None,
        note="Ocak girişindeki ham Oltu taşı parçaları.",
    ),
    SeedObservation("c_ararat", "can", "Mount Ararat", 39.6989, 44.2987, _rel(-1, 3)),
    SeedObservation(
        "c_sepiolite",
        "can",
        "Sepiolite",
        39.8000,
        30.6500,
        _at(2026, 9, 12, 15, 0),
        visibility="private",
    ),
    # Zeynep (private profile): followers-only content.
    SeedObservation(
        "z_apollo",
        "zeynep",
        "Parnassius apollo",
        40.8000,
        41.2000,
        _at(2026, 7, 8, 11, 20),
        visibility="followers",
    ),
    SeedObservation(
        "z_ladybird",
        "zeynep",
        "Coccinella septempunctata",
        39.9189,
        32.8487,
        _at(2026, 6, 3, 16, 0),
        visibility="followers",
    ),
    SeedObservation(
        "z_crocus",
        "zeynep",
        "Crocus ancyrensis",
        39.7645,
        30.5174,
        _at(2026, 3, 20, 9, 50),
        expected="verified",
        visibility="followers",
        approved_by="elif",
        note="Eskişehir'de, bilinen yayılışın batısında açmış bir grup.",
    ),
    # Selin: a pending expert review and a rejected copy of Ayşe's photo.
    SeedObservation(
        "s_anemone",
        "selin",
        "Anemone coronaria",
        39.9311,
        32.8787,
        _at(2026, 4, 15, 13, 0),
        expected="expert_review",
    ),
    SeedObservation(
        "s_pinus_copy",
        "selin",
        "Pinus brutia",
        38.5039,
        27.3687,
        _rel(-2, 6),
        expected="rejected",
        photo_of="a_pinus",
    ),
    SeedObservation(
        "s_platanus", "selin", "Platanus orientalis", 41.0100, 28.9800, _at(2026, 8, 20, 17, 0)
    ),
    SeedObservation("s_fox", "selin", "Vulpes vulpes", 40.9789, 29.0487, _at(2026, 10, 11, 7, 15)),
    # Burak: one verified observation in the active contest.
    SeedObservation("b_travertine", "burak", "Travertine", 37.9256, 29.1348, _rel(-1, 2)),
)

# Ayşe narrows one public observation to her followers (PATCH /observations/{id}).
VISIBILITY_CHANGES: Final[tuple[tuple[str, Literal["followers"]], ...]] = (("a_fox", "followers"),)

RAW_POINTS: Final[tuple[tuple[float, float], ...]] = tuple(
    dict.fromkeys(item.point for item in OBSERVATIONS)
)


# --- Social graph ----------------------------------------------------------------------------

FOLLOWS: Final[tuple[tuple[str, str], ...]] = (
    ("ayse", "mehmet"),
    ("mehmet", "ayse"),
    ("ayse", "elif"),
    ("elif", "ayse"),
    ("ayse", "can"),
    ("can", "ayse"),
    ("ayse", "zeynep"),
    ("mehmet", "elif"),
    ("elif", "mehmet"),
    ("mehmet", "can"),
    ("selin", "ayse"),
    ("ayse", "selin"),
    ("selin", "elif"),
    ("burak", "ayse"),
    ("burak", "can"),
    ("can", "burak"),
    ("deniz", "ayse"),
    ("deniz", "mehmet"),
    ("elif", "can"),
    ("zeynep", "ayse"),
    ("burak", "mehmet"),
)
# Requests to a private profile that stay pending (Zeynep accepts Ayşe's only).
PENDING_FOLLOWS: Final[tuple[tuple[str, str], ...]] = (("can", "zeynep"),)
BLOCKS: Final[tuple[tuple[str, str], ...]] = (("selin", "mehmet"),)


# --- Posts, comments and reactions -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SeedPhoto:
    """A procedural photo of a post or message; ``gps`` is written into its EXIF."""

    key: str
    category_code: str
    gps_of: str  # the observation whose raw point the camera recorded


@dataclass(frozen=True, slots=True)
class SeedPost:
    key: str
    author: str
    kind: Literal["photo", "note"]
    body: str
    visibility: Literal["public", "followers"] = "public"
    photos: tuple[SeedPhoto, ...] = ()
    expected: Literal["published", "held"] = "published"


HELD_NOTE_KEY: Final = "n_mehmet_colony"

POSTS: Final[tuple[SeedPost, ...]] = (
    SeedPost(
        "p_ayse_sis",
        "ayse",
        "photo",
        "Spil Dağı'nda sabah sisi. Zirveye çıkarken bulutların arasından Manisa ovası göründü.",
        photos=(SeedPhoto("p_ayse_sis_1", "mountain", "a_spil"),),
    ),
    SeedPost(
        "p_elif_kekik",
        "elif",
        "photo",
        "Bozdağ yamaçlarında kekik ve adaçayı kokusu. Herbaryum için iki örnek fotoğrafladım.",
        visibility="followers",
        photos=(
            SeedPhoto("p_elif_kekik_1", "plant", "e_origanum"),
            SeedPhoto("p_elif_kekik_2", "flower", "e_origanum"),
        ),
    ),
    SeedPost(
        "n_mehmet_flamingo",
        "mehmet",
        "note",
        "Gediz Deltası'nda flamingo sayımı: bu sabah gözlem kulesinden dört yüzden fazla büyük flamingo saydık. Dürbününüzü alıp gelin!",
    ),
    SeedPost(
        "n_can_kayac",
        "can",
        "note",
        "Kayaç & Mineral Avı için Erzurum'dayım. Oltu taşı atölyelerini gezmek isteyen var mı?",
    ),
    SeedPost(
        "n_zeynep_kelebek",
        "zeynep",
        "note",
        "Apollo kelebeklerinin uçuş dönemi başladı; gözlem notlarımı takipçilerimle paylaşacağım.",
        visibility="followers",
    ),
    SeedPost(
        HELD_NOTE_KEY,
        "mehmet",
        "note",
        "Birecik'te kelaynakların yuvalandığı kayalık tam burası: https://maps.google.com/?q=37.0512,37.9718",
        expected="held",
    ),
)


def share_target(observation_key: str) -> str:
    """The reference of an observation's share post (created by the feed consumer)."""
    return f"share:{observation_key}"


def post_target(post_key: str) -> str:
    """The reference of a post created through ``POST /posts``."""
    return f"post:{post_key}"


# Discovery notes: captions the authors add to the share posts of their observations.
CAPTIONS: Final[tuple[tuple[str, str], ...]] = (
    (
        "a_anemone",
        "Spil Dağı'nın simgesi anemon lalesi yine açtı. Lütfen çiçekleri koparmayın, yalnızca fotoğraflayın.",
    ),
    (
        "m_flamingo",
        "Gediz Deltası'nın pembe misafirleri. Sabah ışığında yüzlercesi aynı anda havalandı.",
    ),
)


@dataclass(frozen=True, slots=True)
class SeedComment:
    key: str
    author: str
    target: str  # share_target(...) or post_target(...)
    body: str
    parent: str | None = None


SPAM_COMMENT_KEY: Final = "c_burak_spam"

COMMENTS: Final[tuple[SeedComment, ...]] = (
    SeedComment(
        "c_mehmet_anemone",
        "mehmet",
        share_target("a_anemone"),
        "Muhteşem bir kare, renkleri çok canlı!",
    ),
    SeedComment(
        "c_elif_anemone",
        "elif",
        share_target("a_anemone"),
        "Anemon lalesinin bu yıl erken açtığını ben de fark ettim.",
    ),
    SeedComment(
        "c_ayse_reply_elif",
        "ayse",
        share_target("a_anemone"),
        "Evet, şubatın ılık geçmesi etkili olmuş olabilir.",
        parent="c_elif_anemone",
    ),
    SeedComment(
        "c_can_sis",
        "can",
        post_target("p_ayse_sis"),
        "Spil'e bir sonraki çıkışta ben de gelmek isterim.",
    ),
    SeedComment(
        "c_ayse_flamingo",
        "ayse",
        share_target("m_flamingo"),
        "Flamingoları en iyi hangi saatte görebiliriz?",
    ),
    SeedComment(
        "c_mehmet_reply_ayse",
        "mehmet",
        share_target("m_flamingo"),
        "Gün doğumundan hemen sonra gözlem kulesinde olun.",
        parent="c_ayse_flamingo",
    ),
    SeedComment(
        "c_zeynep_sayim",
        "zeynep",
        post_target("n_mehmet_flamingo"),
        "Hafta sonu sayım ekibine katılmak isterim.",
    ),
    SeedComment(
        "c_zeynep_anemone",
        "zeynep",
        share_target("a_anemone"),
        "Bu yamaç için koruma alanı önerisi var mı?",
    ),
    SeedComment(
        "c_elif_erciyes", "elif", share_target("c_erciyes"), "Erciyes'in bu açıdan görünüşü harika."
    ),
    SeedComment(
        "c_ayse_kayac",
        "ayse",
        post_target("n_can_kayac"),
        "Oltu taşı atölyesi listemde, haber ver!",
    ),
    SeedComment(
        SPAM_COMMENT_KEY,
        "burak",
        post_target("p_ayse_sis"),
        "Takipleşelim mi? Profilimde her gün yeni paylaşım var, beğenmeyi unutmayın!",
    ),
    SeedComment(
        "c_deniz_sayim",
        "deniz",
        post_target("n_mehmet_flamingo"),
        "Sayım sonuçlarını topluluk raporuna ekleyelim.",
    ),
    SeedComment(
        "c_can_traverten",
        "can",
        share_target("a_travertine"),
        "Pamukkale travertenleri bu ışıkta bambaşka görünüyor.",
    ),
    SeedComment(
        "c_mehmet_goknar",
        "mehmet",
        share_target("e_abies"),
        "Kazdağı göknarını bu kadar yakından ilk kez görüyorum.",
    ),
    SeedComment(
        "c_selin_agri",
        "selin",
        share_target("c_ararat"),
        "Ağrı Dağı'na tırmanış rotanı paylaşır mısın?",
    ),
)

LIKES: Final[tuple[tuple[str, str], ...]] = (
    *(
        ("ayse", target)
        for target in (
            share_target("m_flamingo"),
            share_target("m_ibis"),
            share_target("e_anemone"),
            share_target("e_abies"),
            share_target("c_erciyes"),
            share_target("c_ararat"),
            share_target("z_apollo"),
            post_target("n_mehmet_flamingo"),
            post_target("p_elif_kekik"),
            share_target("b_travertine"),
        )
    ),
    *(
        ("mehmet", target)
        for target in (
            share_target("a_anemone"),
            share_target("a_crocus"),
            share_target("a_liquidambar"),
            share_target("a_caretta"),
            post_target("p_ayse_sis"),
            share_target("e_centaurea"),
            share_target("c_jet"),
            share_target("a_spil"),
        )
    ),
    *(
        ("elif", target)
        for target in (
            share_target("a_anemone"),
            share_target("a_platanus"),
            share_target("m_flamingo"),
            post_target("p_ayse_sis"),
            share_target("a_origanum"),
            share_target("m_tarichi"),
        )
    ),
    *(
        ("can", target)
        for target in (
            share_target("a_spil"),
            share_target("a_travertine"),
            share_target("b_travertine"),
            post_target("n_mehmet_flamingo"),
            share_target("a_anemone"),
        )
    ),
    *(
        ("zeynep", target)
        for target in (
            share_target("a_anemone"),
            post_target("p_ayse_sis"),
            share_target("a_fox"),
            share_target("a_ladybird"),
        )
    ),
    *(
        ("selin", target)
        for target in (
            share_target("a_anemone"),
            share_target("e_anemone"),
            post_target("p_ayse_sis"),
            share_target("a_pinus"),
        )
    ),
    *(
        ("deniz", target)
        for target in (
            share_target("a_anemone"),
            share_target("m_flamingo"),
            post_target("n_can_kayac"),
            share_target("e_abies"),
        )
    ),
    *(
        ("burak", target)
        for target in (
            share_target("a_travertine"),
            share_target("c_jet"),
            share_target("c_erciyes"),
        )
    ),
)

BOOKMARKS: Final[tuple[tuple[str, str], ...]] = (
    ("ayse", share_target("m_flamingo")),
    ("ayse", share_target("e_abies")),
    ("ayse", post_target("n_can_kayac")),
    ("mehmet", share_target("a_anemone")),
    ("mehmet", post_target("p_ayse_sis")),
    ("elif", share_target("a_crocus")),
    ("elif", share_target("m_ibis")),
    ("can", share_target("a_spil")),
    ("selin", share_target("a_travertine")),
    ("zeynep", post_target("p_ayse_sis")),
)

SPECIES_BOOKMARKS: Final[tuple[tuple[str, str], ...]] = (
    ("ayse", "Geronticus eremita"),
    ("mehmet", "Phoenicopterus roseus"),
    ("elif", "Centaurea tchihatcheffii"),
    ("zeynep", "Parnassius apollo"),
    ("can", "Jet"),
)


# --- Direct messages -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SeedMessage:
    """One message; its ``client_message_id`` is a UUIDv5 of ``key`` (idempotent sends)."""

    key: str
    sender: str
    kind: Literal["text", "image", "observation_card"]
    body: str | None = None
    observation: str | None = None
    photo: SeedPhoto | None = None


@dataclass(frozen=True, slots=True)
class SeedConversation:
    """A conversation opened by ``opener``; ``readers`` read everything at the end."""

    opener: str
    other: str
    messages: tuple[SeedMessage, ...]
    readers: tuple[str, ...]


CONVERSATIONS: Final[tuple[SeedConversation, ...]] = (
    SeedConversation(
        "ayse",
        "mehmet",
        messages=(
            SeedMessage(
                "dm_ayse_1",
                "ayse",
                "text",
                "Merhaba Mehmet! Spil Dağı'nda anemonlar açmaya başladı.",
            ),
            SeedMessage(
                "dm_mehmet_1",
                "mehmet",
                "text",
                "Harika haber! Bu hafta sonu fotoğraflamaya gelebilirim.",
            ),
            SeedMessage(
                "dm_ayse_2",
                "ayse",
                "observation_card",
                "Geçen hafta kaydettiğim gözlem bu.",
                observation="a_anemone",
            ),
            SeedMessage(
                "dm_ayse_3",
                "ayse",
                "image",
                "Zirve yolundan bir kare.",
                photo=SeedPhoto("dm_ayse_3_photo", "flower", "a_spil"),
            ),
            SeedMessage(
                "dm_mehmet_2",
                "mehmet",
                "text",
                "Fotoğraf çok güzel olmuş. Rotayı birlikte planlayalım mı?",
            ),
            SeedMessage(
                "dm_ayse_4", "ayse", "text", "Olur, cumartesi sabah milli park girişinde buluşalım."
            ),
            SeedMessage("dm_mehmet_3", "mehmet", "text", "Tamam, termosu ben getiririm!"),
        ),
        # Mehmet reads everything; Ayşe keeps one unread message (the last one).
        readers=("mehmet",),
    ),
)


# --- Reports and support ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SeedContentReport:
    reporter: str
    comment: str  # the reported comment's key
    reason: Literal[
        "spam",
        "harassment",
        "inappropriate",
        "misinformation",
        "sensitive_location",
        "copyright",
        "other",
    ]
    details: str


REPORTS: Final[tuple[SeedContentReport, ...]] = (
    SeedContentReport(
        "selin",
        SPAM_COMMENT_KEY,
        "spam",
        "Aynı reklam yorumunu birçok gönderinin altına bırakıyor.",
    ),
)


@dataclass(frozen=True, slots=True)
class SeedTicket:
    key: str
    user: str
    category: Literal["account", "verification", "bug", "abuse", "other"]
    subject: str
    body: str
    answered_by: str | None = None
    response: str | None = None
    final_status: Literal["open", "resolved"] = "open"


TICKETS: Final[tuple[SeedTicket, ...]] = (
    SeedTicket(
        "t_selin_review",
        "selin",
        "verification",
        "Gözlemim neden uzman incelemesinde bekliyor?",
        "Ankara'da fotoğrafladığım anemon lalesi birkaç gündür uzman incelemesinde görünüyor. Bu süreç ne kadar sürer?",
    ),
    SeedTicket(
        "t_zeynep_privacy",
        "zeynep",
        "account",
        "Gizli profilde gözlemlerim haritada görünür mü?",
        "Profilimi gizli yaptım ve gözlemlerimi takipçilere açık paylaşıyorum. Haritada ya da ısı haritasında görünürler mi?",
        answered_by="deniz",
        response="Takipçilere açık ve gizli gözlemler haritada, ısı haritasında ve keşfet akışında hiç görünmez; yalnızca kabul ettiğiniz takipçiler görebilir.",
        final_status="resolved",
    ),
)


# --- Contests, events and announcements ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SeedBadge:
    """A prize-only badge (``contest_prize``): created inactive, awarded only as a prize."""

    code: str
    name_tr: str
    name_en: str
    description_tr: str
    description_en: str


PRIZE_BADGES: Final[tuple[SeedBadge, ...]] = (
    SeedBadge(
        "manisa_endemik_flora_2026",
        "Manisa Flora Ödülü 2026",
        "Manisa Flora Prize 2026",
        "Manisa Endemik Flora Haftası 2026'nın kazananlarına verildi.",
        "Awarded to the winners of the Manisa Endemic Flora Week 2026.",
    ),
)

ContestTarget = Literal["archived", "finalized", "finished", "active", "scheduled", "draft"]


@dataclass(frozen=True, slots=True)
class SeedContest:
    """A contest and the lifecycle state the seed leaves it in.

    ``target`` of a historical contest (absolute dates) is fixed; an
    anchor-relative one follows its dates at the real now
    (:func:`app.seed.clock.implied_contest_state`), except a draft.
    """

    slug: str
    title: str
    description: str
    rules_text: str
    scoring_rule: Literal["unique_species", "verified_count", "rarity_weighted", "endemic_count"]
    starts: When
    ends: When
    target: ContestTarget
    categories: tuple[str, ...] = ()
    region_name: str | None = None
    region_box: Box | None = None
    endemic_only: bool = False
    prize_badge: str | None = None
    participants: tuple[str, ...] = ()

    @property
    def is_historical(self) -> bool:
        return isinstance(self.starts, datetime)

    @property
    def region_geojson(self) -> dict[str, object] | None:
        if self.region_box is None:
            return None
        lon_min, lat_min, lon_max, lat_max = self.region_box
        ring = [
            [lon_min, lat_min],
            [lon_max, lat_min],
            [lon_max, lat_max],
            [lon_min, lat_max],
            [lon_min, lat_min],
        ]
        return {"type": "Polygon", "coordinates": [ring]}


MANISA_REGION: Final[Box] = (27.20, 38.45, 27.80, 38.80)

CONTESTS: Final[tuple[SeedContest, ...]] = (
    SeedContest(
        "bahar-biyoblitz-2025",
        "Bahar BiyoBlitz 2025",
        "Bir haftada olabildiğince çok doğrulanmış gözlem: her kategori sayılır.",
        "Yarışma süresince çekilen, doğrulanmış ve herkese açık her gözlem bir puandır.",
        "verified_count",
        _at(2025, 4, 19, 0, 0),
        _at(2025, 4, 27, 23, 59),
        "archived",
        participants=("mehmet", "ayse"),
    ),
    SeedContest(
        "manisa-endemik-flora-haftasi-2026",
        "Manisa Endemik Flora Haftası 2026",
        "Spil Dağı ve Manisa ovasının endemik çiçeklerini ve bitkilerini belgeleyin.",
        "Yalnızca Manisa bölgesinde çekilmiş, doğrulanmış ve herkese açık endemik çiçek ve bitki gözlemleri sayılır.",
        "endemic_count",
        _at(2026, 4, 6, 0, 0),
        _at(2026, 4, 13, 23, 59),
        "finalized",
        categories=("flower", "plant"),
        region_name="Manisa",
        region_box=MANISA_REGION,
        endemic_only=True,
        prize_badge="manisa_endemik_flora_2026",
        participants=("ayse", "elif"),
    ),
    SeedContest(
        "agac-dostlari-haftasi",
        "Ağaç Dostları Haftası",
        "Çevrenizdeki ağaç türlerini keşfedin ve kaydedin.",
        "Her farklı ağaç türü bir puandır.",
        "unique_species",
        _rel(-8),
        _rel(-1),
        "finished",
        categories=("tree",),
        participants=("ayse", "elif", "mehmet"),
    ),
    SeedContest(
        "kayac-ve-mineral-avi",
        "Kayaç & Mineral Avı",
        "Kayaçları, mineralleri ve dağları fotoğraflayın; en çok farklı türü kaydeden kazanır.",
        "Kayaç ve dağ kategorilerindeki her farklı tür bir puandır.",
        "unique_species",
        _rel(-3),
        _rel(11),
        "active",
        categories=("rock", "mountain"),
        participants=("can", "ayse", "burak"),
    ),
    SeedContest(
        "kus-gocu-gozlem-haftasi",
        "Kuş Göçü Gözlem Haftası",
        "Göç yollarındaki kuşları ve diğer hayvanları gözlemleyin.",
        "Hayvan kategorisindeki her doğrulanmış gözlem bir puandır.",
        "verified_count",
        _rel(7),
        _rel(14),
        "scheduled",
        categories=("animal",),
        participants=("mehmet",),
    ),
    SeedContest(
        "karadeniz-orkideleri-sayimi",
        "Karadeniz Orkideleri Sayımı",
        "Karadeniz yaylalarındaki orkide türlerinin sayımı (hazırlık aşamasında).",
        "Ayrıntılar yayımlanınca duyurulacak.",
        "unique_species",
        _rel(30),
        _rel(40),
        "draft",
        categories=("flower",),
    ),
)


@dataclass(frozen=True, slots=True)
class SeedEvent:
    slug: str
    title: str
    description: str
    kind: Literal["field_trip", "workshop", "bioblitz", "ceremony", "online", "other"]
    starts: When
    ends: When
    target: Literal["published", "cancelled", "completed"]
    location_name: str | None = None
    meeting_point: tuple[float, float] | None = None
    contest: str | None = None
    gallery: tuple[str, ...] = ()  # observation keys whose photos form the gallery


EVENTS: Final[tuple[SeedEvent, ...]] = (
    SeedEvent(
        "manisa-endemik-flora-odul-toreni-2026",
        "Manisa Endemik Flora Haftası Ödül Töreni",
        "Manisa Endemik Flora Haftası 2026'nın kazananları ödüllerini aldı.",
        "ceremony",
        _at(2026, 4, 18, 14, 0),
        _at(2026, 4, 18, 16, 0),
        "completed",
        location_name="Manisa Kültür ve Sanat Merkezi",
        contest="manisa-endemik-flora-haftasi-2026",
        gallery=("a_anemone", "e_anemone"),
    ),
    SeedEvent(
        "spil-dagi-bahar-yuruyusu",
        "Spil Dağı Bahar Yürüyüşü",
        "Rehber eşliğinde Spil Dağı'nın endemik çiçeklerini tanıma yürüyüşü.",
        "field_trip",
        _rel(20),
        _rel(20, 6),
        "published",
        location_name="Spil Dağı Milli Parkı girişi",
        meeting_point=(38.5833, 27.3611),
    ),
    SeedEvent(
        "doga-fotografciligi-atolyesi",
        "Doğa Fotoğrafçılığı Atölyesi",
        "Makro çekim ve ışık kullanımı üzerine uygulamalı atölye.",
        "workshop",
        _rel(12),
        _rel(12, 3),
        "cancelled",
        location_name="İzmir",
    ),
)


@dataclass(frozen=True, slots=True)
class SeedAnnouncement:
    title: str
    body: str
    kind: Literal["system", "contest", "event", "maintenance"]
    published: bool
    is_pinned: bool = False
    contest: str | None = None
    event: str | None = None


ANNOUNCEMENTS: Final[tuple[SeedAnnouncement, ...]] = (
    SeedAnnouncement(
        "Circuif'e hoş geldiniz!",
        "Doğada gördüklerinizi fotoğraflayın, doğrulanmış gözlemlerle keşif ajandanızı doldurun ve topluluğa katılın.",
        "system",
        published=True,
        is_pinned=True,
    ),
    SeedAnnouncement(
        "Kayaç & Mineral Avı başladı",
        "Kayaçları, mineralleri ve dağları fotoğraflayın; en çok farklı türü kaydeden kazanır.",
        "contest",
        published=True,
        contest="kayac-ve-mineral-avi",
    ),
    SeedAnnouncement(
        "Spil Dağı Bahar Yürüyüşü'ne katılın",
        "Rehberli yürüyüşte Spil Dağı'nın endemik çiçeklerini birlikte tanıyacağız.",
        "event",
        published=True,
        event="spil-dagi-bahar-yuruyusu",
    ),
    SeedAnnouncement(
        "Planlı bakım çalışması",
        "Veritabanı bakımı sırasında uygulama kısa bir süre salt okunur çalışacak.",
        "maintenance",
        published=False,
    ),
)


# --- Lookups by key --------------------------------------------------------------------------

_USERS_BY_KEY: Final = MappingProxyType({item.key: item for item in USERS})
_SPECIES_BY_NAME: Final = MappingProxyType({item.scientific_name: item for item in SPECIES})
_OBSERVATIONS_BY_KEY: Final = MappingProxyType({item.key: item for item in OBSERVATIONS})


def user(key: str) -> SeedUser:
    return _USERS_BY_KEY[key]


def species(scientific_name: str) -> SeedSpecies:
    return _SPECIES_BY_NAME[scientific_name]


def observation(key: str) -> SeedObservation:
    return _OBSERVATIONS_BY_KEY[key]
