"""Species encyclopedia service: the module's public interface.

Other modules use only the functions and value types of this module, never
``app.modules.species.models``:

* :func:`get_species_brief`, :func:`get_species_briefs`,
  :func:`find_species_by_scientific_names` -> :class:`SpeciesBrief`;
* :func:`category_exists`, :func:`list_categories`, :func:`cached_categories`;
* :func:`habitat_relation` -> :class:`HabitatRelation` (computed in PostGIS);
* :func:`rarity_facts` -> :class:`RarityFacts` and :func:`rarity_of` (feed
  ranking, contest scores, badges), :func:`species_in_habitat` ("discoverable
  here"), :func:`category_codes` (the verified species' category of
  projections), :func:`species_ids_in_category` (map filters);
* :func:`create_species`, :func:`add_reference_media` (tests now, the seed and
  curation tools later).

Services receive an :class:`~sqlalchemy.ext.asyncio.AsyncSession` and never
commit; the caller owns the transaction.

Privacy (FOG-6): the habitat polygon never leaves the database through this
module (briefs carry ``has_habitat_range`` only), and the raw point handed to
:func:`habitat_relation` travels as bound parameters, is never logged and
never appears in an error message.

Search
------
:func:`search_species` ranks entries by pg_trgm ``word_similarity`` of the
query against the scientific, Turkish and English names, after folding both
sides the same way (:func:`fold_search_text` in Python, :func:`folded_name`
in SQL): the Turkish letters (c and s with cedilla, g with breve, o and u
with diaeresis, the dotless i and the dotted capital I) and the circumflex
vowels map to their ASCII base letters, and everything is lower cased.
"cigdem", "ÇİĞDEM" and "çiğdem" therefore all find *Çiğdem*, and a name
with a dotless i is found whether the query spells it with a dotless i, a
plain i or a capital I (Turkish casing lowers ``I`` to the dotless i, other
locales to ``i``: folding makes every spelling equal). Exact name matches
rank first, then names with a word starting with the query, then the rest by
similarity (at least :data:`MIN_SEARCH_SIMILARITY`); ties are broken by
scientific name and id.

Cost: the folded expressions cannot use the trigram indexes on the raw
columns, so a search evaluates every active entry (about 17 microseconds per
entry on the development machine: ~20 ms for 1,000 entries, ~90 ms for
5,000). That suits a curated encyclopedia of a few thousand entries; a much
larger one needs a trigram GIN index on the folded names (a migration).
"""

from __future__ import annotations

import math
import unicodedata
import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final

import sqlalchemy as sa
import structlog
from geoalchemy2 import Geography
from geoalchemy2.shape import from_shape
from redis.exceptions import RedisError
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.core.db import violated_constraint
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.geo import SRID_WGS84
from app.core.orm import uuid_array_param, uuid_in
from app.core.pagination import CursorCodec, keyset_condition, paginate
from app.core.redis import JsonCache, redis_manager
from app.core.storage import KeySpace
from app.modules.species.enums import EntityKind, IucnStatus, TaxonRank
from app.modules.species.models import Species, SpeciesMedia, TaxonCategory
from app.modules.species.schemas import SpeciesCreate, collapse_whitespace, parse_habitat_wkt

logger = structlog.get_logger(__name__)

# --- Constants -------------------------------------------------------------------------------

CATEGORY_CACHE_NAMESPACE: Final = "species"
# Versioned: a change of the cached shape must not be read by older code.
CATEGORY_CACHE_KEY: Final = "categories:v1"
CATEGORY_CACHE_TTL_SECONDS: Final = 600

BROWSE_CURSOR_SCOPE: Final = "species.browse"

# Letters or digits a query needs (trigram matching ignores everything else),
# and its maximum length.
MIN_SEARCH_QUERY_LENGTH: Final = 2
MAX_SEARCH_QUERY_LENGTH: Final = 100
# Minimum pg_trgm word_similarity of a fuzzy (non-prefix) match.
MIN_SEARCH_SIMILARITY: Final = 0.4

# Turkish letters (and circumflex vowels) and the ASCII letters they fold to.
# The same pairs drive the Python and the SQL folding, so both always agree.
_FOLD_FROM: Final = "çÇğĞıİöÖşŞüÜâÂîÎûÛ"
_FOLD_TO: Final = "cCgGiIoOsSuUaAiIuU"
_FOLD_TABLE: Final = str.maketrans(_FOLD_FROM, _FOLD_TO)

_SCIENTIFIC_NAME_CONSTRAINT: Final = "uq_species_encyclopedia_scientific_name"
_CATEGORY_FK_CONSTRAINT: Final = "fk_species_encyclopedia_category_code_taxon_categories"
_MEDIA_UNIQUE_CONSTRAINT: Final = "uq_species_media_media_id"
_MEDIA_FK_CONSTRAINT: Final = "fk_species_media_media_id_media_assets"

_OBJECT_KEY_MAX_LENGTH: Final = 512
_SOURCE_URL_MAX_LENGTH: Final = 1024
_LICENSE_MAX_LENGTH: Final = 64
_ATTRIBUTION_MAX_LENGTH: Final = 255
_MAX_SORT_ORDER: Final = 32767
# Reference images are served from the public bucket: client-writable upload
# keys and ingested originals (which may carry EXIF GPS) are never referenced.
_FORBIDDEN_KEY_PREFIXES: Final = (f"{KeySpace.UPLOADS}/", f"{KeySpace.INGESTED}/")


# --- Errors ----------------------------------------------------------------------------------


class SpeciesNotFoundError(NotFoundError):
    default_code = "species_not_found"
    default_detail = "The species was not found."


class UnknownCategoryError(ValidationError):
    default_code = "unknown_category"
    default_detail = "The category does not exist."


class SpeciesExistsError(ConflictError):
    default_code = "species_exists"
    default_detail = "A species with this scientific name already exists."


class InvalidSearchQueryError(ValidationError):
    default_code = "invalid_search_query"
    default_detail = (
        f"The search text needs at least {MIN_SEARCH_QUERY_LENGTH} letters or digits "
        f"and at most {MAX_SEARCH_QUERY_LENGTH} characters."
    )


class InvalidReferenceImageError(ValidationError):
    default_code = "invalid_reference_image"
    default_detail = "The reference image is invalid."


class ReferenceMediaTakenError(ConflictError):
    default_code = "reference_media_taken"
    default_detail = "The media asset is already an encyclopedia image."


class ReferenceMediaNotFoundError(ValidationError):
    default_code = "unknown_media"
    default_detail = "The media asset does not exist."


# --- Value types -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SpeciesBrief:
    """What other modules know about an encyclopedia entry (never the polygon).

    ``active_months`` is sorted (``None``: observable all year);
    ``external_refs`` is a copy of the identifiers in external databases (the
    GBIF taxon key is ``external_refs["gbif_key"]``).
    """

    id: uuid.UUID
    scientific_name: str
    common_name_tr: str | None
    common_name_en: str | None
    category_code: str
    is_endemic: bool
    is_protected: bool
    iucn_status: IucnStatus | None
    is_location_sensitive: bool
    rarity_score: float
    active_months: tuple[int, ...] | None
    external_refs: dict[str, Any]
    has_habitat_range: bool
    is_active: bool


@dataclass(frozen=True, slots=True)
class CategoryBrief:
    code: str
    name_tr: str
    name_en: str
    kind: EntityKind
    icon_key: str | None
    sort_order: int


@dataclass(frozen=True, slots=True)
class HabitatRelation:
    """Position of a point relative to a species' habitat range.

    ``has_range`` is False when the species has no range (``inside`` and
    ``distance_m`` are then ``None``). ``distance_m`` is the geodesic distance
    in metres to the range, 0 when ``inside``.
    """

    has_range: bool
    inside: bool | None
    distance_m: float | None


@dataclass(frozen=True, slots=True)
class ReferenceImage:
    """A curated encyclopedia image; ``object_key`` lives in the public bucket."""

    id: uuid.UUID
    species_id: uuid.UUID
    media_id: uuid.UUID | None
    object_key: str
    license: str | None
    attribution: str | None
    source_url: str | None
    is_primary: bool
    sort_order: int


@dataclass(frozen=True, slots=True)
class SpeciesProfile:
    """An entry with its descriptive fields and images (the detail endpoint)."""

    brief: SpeciesBrief
    taxon_rank: TaxonRank | None
    kingdom: str | None
    phylum: str | None
    class_name: str | None
    order_name: str | None
    family: str | None
    genus: str | None
    description: str | None
    endemic_region: str | None
    images: tuple[ReferenceImage, ...]
    cover: ReferenceImage | None


@dataclass(frozen=True, slots=True)
class SpeciesFilters:
    """Listing filters; ``None`` means "either"."""

    category_code: str | None = None
    is_endemic: bool | None = None
    is_protected: bool | None = None
    is_location_sensitive: bool | None = None


# --- Briefs ----------------------------------------------------------------------------------

_BRIEF_COLUMNS: Final = (
    Species.id,
    Species.scientific_name,
    Species.common_name_tr,
    Species.common_name_en,
    Species.category_code,
    Species.is_endemic,
    Species.is_protected,
    Species.iucn_status,
    Species.is_location_sensitive,
    Species.rarity_score,
    Species.active_months,
    Species.external_refs,
    Species.habitat_polygon.is_not(None).label("has_habitat_range"),
    Species.is_active,
)


def _brief(source: Any, *, has_habitat_range: bool) -> SpeciesBrief:
    """Brief of a ``_BRIEF_COLUMNS`` row or a loaded :class:`Species`."""
    months = source.active_months
    return SpeciesBrief(
        id=source.id,
        scientific_name=source.scientific_name,
        common_name_tr=source.common_name_tr,
        common_name_en=source.common_name_en,
        category_code=source.category_code,
        is_endemic=source.is_endemic,
        is_protected=source.is_protected,
        iucn_status=source.iucn_status,
        is_location_sensitive=source.is_location_sensitive,
        rarity_score=float(source.rarity_score),
        active_months=tuple(sorted(months)) if months is not None else None,
        external_refs=dict(source.external_refs or {}),
        has_habitat_range=has_habitat_range,
        is_active=source.is_active,
    )


def _row_brief(row: Any) -> SpeciesBrief:
    return _brief(row, has_habitat_range=bool(row.has_habitat_range))


async def get_species_brief(session: AsyncSession, species_id: uuid.UUID) -> SpeciesBrief | None:
    """The brief of an entry (active or not), or ``None`` if it does not exist."""
    query = sa.select(*_BRIEF_COLUMNS).where(Species.id == species_id)
    row = (await session.execute(query)).first()
    return _row_brief(row) if row is not None else None


# Batch lookups built once (the feed and map read paths run them on every request).
_SPECIES_BRIEFS: Final = sa.select(*_BRIEF_COLUMNS).where(
    Species.id == sa.any_(uuid_array_param("species_ids"))
)


async def get_species_briefs(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, SpeciesBrief]:
    """Briefs of the existing entries among ``ids`` (active or not), by id."""
    wanted = list(set(ids))
    if not wanted:
        return {}
    rows = await session.execute(_SPECIES_BRIEFS, {"species_ids": wanted})
    return {row.id: _row_brief(row) for row in rows}


def normalize_scientific_name(name: str) -> str:
    """NFC, whitespace collapsed, stripped: how scientific names are stored."""
    return collapse_whitespace(name)


async def find_species_by_scientific_names(
    session: AsyncSession, names: Iterable[str], *, active_only: bool = True
) -> dict[str, SpeciesBrief]:
    """Resolve scientific names (e.g. classifier predictions) to encyclopedia entries.

    Matching ignores case and surrounding/repeated whitespace. When several
    entries differ only in case, the one spelled exactly like the name wins;
    if none is, the name stays unresolved rather than picking one at random.
    The result is keyed by the names as passed in; unresolved names are
    absent. Inactive (retired) entries are never resolved unless
    ``active_only`` is False.
    """
    normalized = {name: normalize_scientific_name(name) for name in names if isinstance(name, str)}
    lowered = {value.lower() for value in normalized.values() if value}
    if not lowered:
        return {}
    query = sa.select(*_BRIEF_COLUMNS).where(sa.func.lower(Species.scientific_name).in_(lowered))
    if active_only:
        query = query.where(Species.is_active)
    candidates: dict[str, list[SpeciesBrief]] = {}
    for row in await session.execute(query):
        brief = _row_brief(row)
        candidates.setdefault(brief.scientific_name.lower(), []).append(brief)

    resolved: dict[str, SpeciesBrief] = {}
    for original, value in normalized.items():
        matches = candidates.get(value.lower(), [])
        exact = [brief for brief in matches if brief.scientific_name == value]
        if exact:
            resolved[original] = exact[0]
        elif len(matches) == 1:
            resolved[original] = matches[0]
    return resolved


# --- Categories ------------------------------------------------------------------------------


async def category_exists(session: AsyncSession, code: str) -> bool:
    """Whether ``code`` is an active category (one offered at upload)."""
    found = await session.scalar(
        sa.select(sa.literal(True)).where(TaxonCategory.code == code, TaxonCategory.is_active)
    )
    return bool(found)


async def list_categories(session: AsyncSession) -> list[CategoryBrief]:
    """Active categories in display order (``sort_order``, then code)."""
    rows = await session.scalars(
        sa.select(TaxonCategory)
        .where(TaxonCategory.is_active)
        .order_by(TaxonCategory.sort_order, TaxonCategory.code)
    )
    return [
        CategoryBrief(
            code=row.code,
            name_tr=row.name_tr,
            name_en=row.name_en,
            kind=EntityKind(row.kind),
            icon_key=row.icon_key,
            sort_order=row.sort_order,
        )
        for row in rows
    ]


def _category_cache() -> JsonCache:
    return JsonCache(
        redis_manager.client,
        key_prefix=redis_manager.key_prefix,
        namespace=CATEGORY_CACHE_NAMESPACE,
    )


def _category_to_json(category: CategoryBrief) -> dict[str, Any]:
    return {
        "code": category.code,
        "name_tr": category.name_tr,
        "name_en": category.name_en,
        "kind": category.kind.value,
        "icon_key": category.icon_key,
        "sort_order": category.sort_order,
    }


def _category_from_json(item: Mapping[str, Any]) -> CategoryBrief:
    return CategoryBrief(
        code=str(item["code"]),
        name_tr=str(item["name_tr"]),
        name_en=str(item["name_en"]),
        kind=EntityKind(item["kind"]),
        icon_key=None if item["icon_key"] is None else str(item["icon_key"]),
        sort_order=int(item["sort_order"]),
    )


async def cached_categories(session: AsyncSession) -> list[CategoryBrief]:
    """:func:`list_categories` through the Redis cache (TTL :data:`CATEGORY_CACHE_TTL_SECONDS`).

    Categories change only through migrations or curation, so ten minutes of
    staleness is harmless (:func:`invalidate_category_cache` ends it at once).
    The cache is an optimisation: when Redis fails, the categories are read
    from the database and a warning is logged.
    """

    async def load() -> list[dict[str, Any]]:
        return [_category_to_json(category) for category in await list_categories(session)]

    try:
        cached = await _category_cache().get_or_set(
            CATEGORY_CACHE_KEY, load, ttl_seconds=CATEGORY_CACHE_TTL_SECONDS
        )
    except RedisError as exc:
        logger.warning("species_category_cache_unavailable", error=type(exc).__name__)
        return await list_categories(session)
    return [_category_from_json(item) for item in cached]


async def invalidate_category_cache() -> None:
    """Drop the cached categories (after a category was added or changed)."""
    await _category_cache().delete(CATEGORY_CACHE_KEY)


# --- Habitat ---------------------------------------------------------------------------------


def _check_point(latitude: float, longitude: float) -> None:
    # The message never quotes the values: they are a raw observation point.
    valid = (
        isinstance(latitude, int | float)
        and isinstance(longitude, int | float)
        and not isinstance(latitude, bool)
        and not isinstance(longitude, bool)
        and math.isfinite(latitude)
        and math.isfinite(longitude)
        and -90.0 <= latitude <= 90.0
        and -180.0 <= longitude <= 180.0
    )
    if not valid:
        msg = "latitude and longitude must be finite WGS84 degrees"
        raise ValueError(msg)


async def habitat_relation(
    session: AsyncSession, species_id: uuid.UUID, *, latitude: float, longitude: float
) -> HabitatRelation:
    """Whether the point lies in the species' habitat range, and how far from it.

    Computed by PostGIS on ``geography`` (geodesic, metres): ``ST_Covers`` (a
    point on the boundary counts as inside) and ``ST_Distance``. The point is
    a bound parameter; it is never logged or quoted in an error. Raises
    :class:`SpeciesNotFoundError` for an unknown species and
    :class:`ValueError` for coordinates that are not finite WGS84 degrees.
    """
    _check_point(latitude, longitude)
    point = sa.cast(
        sa.func.ST_SetSRID(
            sa.func.ST_MakePoint(
                sa.bindparam(None, float(longitude), type_=sa.Double()),
                sa.bindparam(None, float(latitude), type_=sa.Double()),
            ),
            SRID_WGS84,
        ),
        Geography(srid=SRID_WGS84),
    )
    habitat = sa.cast(Species.habitat_polygon, Geography(srid=SRID_WGS84))
    row = (
        await session.execute(
            sa.select(
                Species.habitat_polygon.is_not(None).label("has_range"),
                sa.func.ST_Covers(habitat, point).label("inside"),
                sa.func.ST_Distance(habitat, point).label("distance_m"),
            ).where(Species.id == species_id)
        )
    ).first()
    if row is None:
        raise SpeciesNotFoundError
    if not row.has_range:
        return HabitatRelation(has_range=False, inside=None, distance_m=None)
    return HabitatRelation(
        has_range=True, inside=bool(row.inside), distance_m=float(row.distance_m)
    )


# --- Listing and search ----------------------------------------------------------------------


def fold_search_text(text: str) -> str:
    """Fold text for search: NFKC, Turkish letters to ASCII, lower case, single spaces."""
    normalized = unicodedata.normalize("NFKC", text)
    return " ".join(normalized.translate(_FOLD_TABLE).lower().split())


def folded_name(
    column: sa.ColumnExpressionArgument[str | None],
) -> sa.ColumnElement[str | None]:
    """The SQL counterpart of :func:`fold_search_text` for a stored (normalised) name."""
    return sa.func.lower(sa.func.translate(column, _FOLD_FROM, _FOLD_TO))


def _filter_clauses(filters: SpeciesFilters) -> list[sa.ColumnExpressionArgument[bool]]:
    clauses: list[sa.ColumnExpressionArgument[bool]] = [Species.is_active]
    if filters.category_code is not None:
        clauses.append(Species.category_code == filters.category_code)
    if filters.is_endemic is not None:
        clauses.append(Species.is_endemic.is_(filters.is_endemic))
    if filters.is_protected is not None:
        clauses.append(Species.is_protected.is_(filters.is_protected))
    if filters.is_location_sensitive is not None:
        clauses.append(Species.is_location_sensitive.is_(filters.is_location_sensitive))
    return clauses


async def browse_species(
    session: AsyncSession,
    *,
    filters: SpeciesFilters,
    limit: int,
    codec: CursorCodec,
    cursor: str | None = None,
) -> tuple[list[SpeciesBrief], str | None]:
    """Active entries in ``(scientific_name, id)`` order, one keyset page.

    Returns the page and the cursor of the next page (``None`` on the last).
    """
    query = sa.select(*_BRIEF_COLUMNS).where(*_filter_clauses(filters))
    after = codec.decode_optional(cursor, scope=BROWSE_CURSOR_SCOPE, types=(str, uuid.UUID))
    if after is not None:
        query = query.where(
            keyset_condition((Species.scientific_name.expression, Species.id.expression), after)
        )
    query = query.order_by(Species.scientific_name, Species.id).limit(limit + 1)
    briefs = [_row_brief(row) for row in await session.execute(query)]
    return paginate(
        briefs,
        limit=limit,
        codec=codec,
        scope=BROWSE_CURSOR_SCOPE,
        key=lambda brief: (brief.scientific_name, brief.id),
    )


def normalize_search_query(text: str) -> str:
    """The folded query; :class:`InvalidSearchQueryError` unless it has at least
    :data:`MIN_SEARCH_QUERY_LENGTH` letters or digits and at most
    :data:`MAX_SEARCH_QUERY_LENGTH` characters."""
    folded = fold_search_text(text)
    letters = sum(character.isalnum() for character in folded)
    if letters < MIN_SEARCH_QUERY_LENGTH or len(folded) > MAX_SEARCH_QUERY_LENGTH:
        raise InvalidSearchQueryError
    return folded


def search_statement(query_text: str, *, filters: SpeciesFilters, limit: int) -> sa.Select[Any]:
    """The ranked search over the folded query (see the module docstring).

    LIKE wildcards in the query match literally (``autoescape``).
    """
    names = [
        folded_name(Species.scientific_name),
        folded_name(Species.common_name_tr),
        folded_name(Species.common_name_en),
    ]
    exact = sa.or_(*(name == query_text for name in names))
    # A word of the name starts with the query: " <name>" contains " <query>".
    word_prefix = sa.or_(
        *(
            sa.literal(" ").concat(name).contains(f" {query_text}", autoescape=True)
            for name in names
        )
    )
    match_rank = sa.case((exact, 2), (word_prefix, 1), else_=0)
    score = sa.func.greatest(*(sa.func.word_similarity(query_text, name) for name in names))
    return (
        sa.select(*_BRIEF_COLUMNS)
        .where(*_filter_clauses(filters))
        .where(sa.or_(match_rank > 0, score >= MIN_SEARCH_SIMILARITY))
        .order_by(match_rank.desc(), score.desc(), Species.scientific_name, Species.id)
        .limit(limit)
    )


async def search_species(
    session: AsyncSession, text: str, *, filters: SpeciesFilters, limit: int
) -> list[SpeciesBrief]:
    """The ``limit`` best matching active entries for ``text`` (see the module docstring)."""
    query = search_statement(normalize_search_query(text), filters=filters, limit=limit)
    return [_row_brief(row) for row in await session.execute(query)]


# --- Reference images ------------------------------------------------------------------------


def _reference_image(row: SpeciesMedia) -> ReferenceImage:
    return ReferenceImage(
        id=row.id,
        species_id=row.species_id,
        media_id=row.media_id,
        object_key=row.object_key,
        license=row.license,
        attribution=row.attribution,
        source_url=row.source_url,
        is_primary=row.is_primary,
        sort_order=row.sort_order,
    )


async def list_reference_images(
    session: AsyncSession, species_id: uuid.UUID
) -> list[ReferenceImage]:
    """The entry's images in curated order (``sort_order``, then creation)."""
    rows = await session.scalars(
        sa.select(SpeciesMedia)
        .where(SpeciesMedia.species_id == species_id)
        .order_by(SpeciesMedia.sort_order, SpeciesMedia.created_at, SpeciesMedia.id)
    )
    return [_reference_image(row) for row in rows]


def choose_cover(images: Iterable[ReferenceImage]) -> ReferenceImage | None:
    """The cover among an entry's images: the primary one, else the first in curated order."""
    ordered = sorted(images, key=lambda image: (not image.is_primary, image.sort_order))
    return ordered[0] if ordered else None


async def cover_images(
    session: AsyncSession, species_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, ReferenceImage]:
    """The cover image of each entry (the rule of :func:`choose_cover`), by species id."""
    if not species_ids:
        return {}
    rows = await session.scalars(
        sa.select(SpeciesMedia)
        .where(SpeciesMedia.species_id.in_(set(species_ids)))
        .ext(distinct_on(SpeciesMedia.species_id))
        .order_by(
            SpeciesMedia.species_id,
            SpeciesMedia.is_primary.desc(),
            SpeciesMedia.sort_order,
            SpeciesMedia.created_at,
            SpeciesMedia.id,
        )
    )
    return {row.species_id: _reference_image(row) for row in rows}


def _optional_text(value: str | None, *, field: str, max_length: int) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > max_length:
        raise InvalidReferenceImageError(f"{field} is longer than {max_length} characters.")
    return stripped


def _checked_object_key(object_key: str) -> str:
    key = object_key.strip()
    if not key or len(key) > _OBJECT_KEY_MAX_LENGTH or key != object_key:
        raise InvalidReferenceImageError(
            f"object_key must be 1..{_OBJECT_KEY_MAX_LENGTH} characters without padding."
        )
    if key.startswith(("/", *_FORBIDDEN_KEY_PREFIXES)):
        raise InvalidReferenceImageError(
            "object_key must be a public object, never an upload or an ingested original."
        )
    return key


def _checked_source_url(source_url: str | None) -> str | None:
    url = _optional_text(source_url, field="source_url", max_length=_SOURCE_URL_MAX_LENGTH)
    if url is not None and not url.lower().startswith(("https://", "http://")):
        raise InvalidReferenceImageError("source_url must be an http(s) URL.")
    return url


async def add_reference_media(
    session: AsyncSession,
    species_id: uuid.UUID,
    *,
    media_id: uuid.UUID | None,
    object_key: str,
    license: str | None,
    attribution: str | None,
    source_url: str | None,
    is_primary: bool,
) -> ReferenceImage:
    """Add a curated image to an entry, after its existing images.

    ``media_id`` is the image's media asset (purpose ``species_reference``),
    so that its hashes and embedding take part in duplicate detection;
    ``object_key`` is its object in the public bucket. ``is_primary`` makes it
    the cover image, replacing the previous cover. The entry's row is locked
    (``FOR NO KEY UPDATE``) so concurrent additions serialise their order and
    cover changes. Raises :class:`SpeciesNotFoundError`,
    :class:`ReferenceMediaNotFoundError`, :class:`ReferenceMediaTakenError` or
    :class:`InvalidReferenceImageError`. Flushes, never commits.
    """
    key = _checked_object_key(object_key)
    license_text = _optional_text(license, field="license", max_length=_LICENSE_MAX_LENGTH)
    attribution_text = _optional_text(
        attribution, field="attribution", max_length=_ATTRIBUTION_MAX_LENGTH
    )
    url = _checked_source_url(source_url)

    locked = await session.scalar(
        sa.select(Species.id).where(Species.id == species_id).with_for_update(key_share=True)
    )
    if locked is None:
        raise SpeciesNotFoundError
    last = await session.scalar(
        sa.select(sa.func.max(SpeciesMedia.sort_order)).where(SpeciesMedia.species_id == species_id)
    )
    sort_order = 0 if last is None else last + 1
    if sort_order > _MAX_SORT_ORDER:
        raise InvalidReferenceImageError("The species has too many images.")

    image = SpeciesMedia(
        species_id=species_id,
        media_id=media_id,
        object_key=key,
        license=license_text,
        attribution=attribution_text,
        source_url=url,
        is_primary=is_primary,
        sort_order=sort_order,
    )
    try:
        async with session.begin_nested():
            if is_primary:
                await session.execute(
                    sa.update(SpeciesMedia)
                    .where(SpeciesMedia.species_id == species_id, SpeciesMedia.is_primary)
                    .values(is_primary=False)
                )
            session.add(image)
            await session.flush()
    except IntegrityError as exc:
        constraint = violated_constraint(exc)
        if constraint == _MEDIA_UNIQUE_CONSTRAINT:
            raise ReferenceMediaTakenError from None
        if constraint == _MEDIA_FK_CONSTRAINT:
            raise ReferenceMediaNotFoundError from None
        raise
    return _reference_image(image)


# --- Entries ---------------------------------------------------------------------------------


async def create_species(session: AsyncSession, data: SpeciesCreate) -> SpeciesBrief:
    """Insert an encyclopedia entry and return its brief. Flushes, never commits.

    Raises :class:`UnknownCategoryError` (no active category ``category_code``)
    and :class:`SpeciesExistsError` (the scientific name is taken).
    """
    if not await category_exists(session, data.category_code):
        raise UnknownCategoryError
    habitat = (
        from_shape(parse_habitat_wkt(data.habitat_wkt), srid=SRID_WGS84, extended=True)
        if data.habitat_wkt is not None
        else None
    )
    species = Species(
        scientific_name=normalize_scientific_name(data.scientific_name),
        common_name_tr=data.common_name_tr,
        common_name_en=data.common_name_en,
        category_code=data.category_code,
        taxon_rank=data.taxon_rank,
        kingdom=data.kingdom,
        phylum=data.phylum,
        class_name=data.class_name,
        order_name=data.order_name,
        family=data.family,
        genus=data.genus,
        description=data.description,
        is_endemic=data.is_endemic,
        is_protected=data.is_protected,
        iucn_status=data.iucn_status,
        endemic_region=data.endemic_region,
        habitat_polygon=habitat,
        active_months=list(data.active_months) if data.active_months is not None else None,
        rarity_score=data.rarity_score,
        external_refs=dict(data.external_refs),
        is_active=data.is_active,
        created_by_id=data.created_by_id,
    )
    try:
        async with session.begin_nested():
            session.add(species)
            await session.flush()
    except IntegrityError as exc:
        constraint = violated_constraint(exc)
        if constraint == _SCIENTIFIC_NAME_CONSTRAINT:
            raise SpeciesExistsError from None
        if constraint == _CATEGORY_FK_CONSTRAINT:
            raise UnknownCategoryError from None
        raise
    return _brief(species, has_habitat_range=habitat is not None)


async def get_species_profile(session: AsyncSession, species_id: uuid.UUID) -> SpeciesProfile:
    """An active entry with its images; :class:`SpeciesNotFoundError` otherwise.

    Inactive (retired) entries are not shown: they answer like missing ones.
    """
    row = (
        await session.execute(
            sa.select(
                Species,
                Species.habitat_polygon.is_not(None).label("has_habitat_range"),
            )
            .options(defer(Species.habitat_polygon, raiseload=True))
            .where(Species.id == species_id, Species.is_active)
        )
    ).first()
    if row is None:
        raise SpeciesNotFoundError
    species: Species = row[0]
    brief = _brief(species, has_habitat_range=bool(row.has_habitat_range))
    images = await list_reference_images(session, species_id)
    return SpeciesProfile(
        brief=brief,
        taxon_rank=species.taxon_rank,
        kingdom=species.kingdom,
        phylum=species.phylum,
        class_name=species.class_name,
        order_name=species.order_name,
        family=species.family,
        genus=species.genus,
        description=species.description,
        endemic_region=species.endemic_region,
        images=tuple(images),
        cover=choose_cover(images),
    )


# --- Projections (Phase 3) -------------------------------------------------------------------

# Rarity floors of the protection flags (see rarity_of).
ENDEMIC_RARITY: Final = 1.0
PROTECTED_RARITY: Final = 0.8
_MONTHS: Final = range(1, 13)


@dataclass(frozen=True, slots=True)
class RarityFacts:
    """What ranking, contest scoring and badges need to know about an entry."""

    species_id: uuid.UUID
    category_code: str
    is_endemic: bool
    is_protected: bool
    rarity_score: float


async def rarity_facts(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, RarityFacts]:
    """:class:`RarityFacts` of the existing entries among ``ids`` (active or not), by id."""
    wanted = set(ids)
    if not wanted:
        return {}
    rows = await session.execute(
        sa.select(
            Species.id,
            Species.category_code,
            Species.is_endemic,
            Species.is_protected,
            Species.rarity_score,
        ).where(uuid_in(Species.id, wanted))
    )
    return {
        row.id: RarityFacts(
            species_id=row.id,
            category_code=row.category_code,
            is_endemic=row.is_endemic,
            is_protected=row.is_protected,
            rarity_score=float(row.rarity_score),
        )
        for row in rows
    }


def rarity_of(facts: RarityFacts) -> float:
    """The rarity of an entry in [0, 1]: its ``rarity_score``, raised to
    :data:`ENDEMIC_RARITY` for endemic and to :data:`PROTECTED_RARITY` for
    protected species. A non-finite score counts as 0."""
    score = facts.rarity_score if math.isfinite(facts.rarity_score) else 0.0
    if facts.is_endemic:
        score = max(score, ENDEMIC_RARITY)
    if facts.is_protected:
        score = max(score, PROTECTED_RARITY)
    return min(1.0, max(0.0, score))


async def species_in_habitat(
    session: AsyncSession, *, latitude: float, longitude: float, month: int
) -> list[uuid.UUID]:
    """Active, NOT location-sensitive entries whose habitat range covers the point
    and that are observable in ``month`` (``active_months`` NULL or containing it).

    Location-sensitive species are never returned: "discoverable here" must
    not confirm where an endemic or protected species lives. The point is
    tested against the polygon in planar WGS84 coordinates (``ST_Covers`` on
    ``geometry``, answered with the GiST index); it is a bound parameter and
    never logged. Ordered by id. Raises :class:`ValueError` for coordinates
    that are not finite WGS84 degrees or a month outside 1..12.
    """
    _check_point(latitude, longitude)
    if isinstance(month, bool) or month not in _MONTHS:
        msg = "month must be an integer from 1 to 12"
        raise ValueError(msg)
    point = sa.func.ST_SetSRID(
        sa.func.ST_MakePoint(
            sa.bindparam(None, float(longitude), type_=sa.Double()),
            sa.bindparam(None, float(latitude), type_=sa.Double()),
        ),
        SRID_WGS84,
    )
    rows = await session.scalars(
        sa.select(Species.id)
        .where(
            Species.is_active,
            Species.is_location_sensitive.is_(False),
            sa.func.ST_Covers(Species.habitat_polygon, point),
            sa.or_(
                Species.active_months.is_(None),
                sa.literal(month, sa.SmallInteger()) == sa.any_(Species.active_months),
            ),
        )
        .order_by(Species.id)
    )
    return list(rows)


_CATEGORY_CODES: Final = sa.select(Species.id, Species.category_code).where(
    Species.id == sa.any_(uuid_array_param("species_ids"))
)


async def category_codes(session: AsyncSession, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    """The category code of every existing entry among ``ids`` (active or not)."""
    wanted = list(set(ids))
    if not wanted:
        return {}
    rows = await session.execute(_CATEGORY_CODES, {"species_ids": wanted})
    return {row.id: row.category_code for row in rows}


async def species_ids_in_category(session: AsyncSession, code: str) -> list[uuid.UUID]:
    """Ids of every entry of a category (active or retired: retired entries keep
    their verified observations), ordered by id; empty for an unknown code."""
    rows = await session.scalars(
        sa.select(Species.id).where(Species.category_code == code).order_by(Species.id)
    )
    return list(rows)
