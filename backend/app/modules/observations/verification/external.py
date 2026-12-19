"""External taxonomic references: cross-checking the decided species with outside data.

:class:`ExternalReferenceSource` is what the ``external_reference`` rule
calls: ``await source.lookup(species, cell=...)`` returns an
:class:`ExternalReferenceResult` (matched, score, source, details, and
whether the check was skipped). ``verification.external_reference``
selects the implementation:

* ``mock`` (:class:`MockExternalReference`): deterministic; matched (score
  1.0) when the species has an ``external_refs`` entry, else inconclusive
  (score 0.5).
* ``gbif`` (:class:`GbifExternalReference`): counts the species' occurrence
  records in GBIF inside the observation's H3 cell at resolution 6 or
  coarser and maps the count to a score.
* ``disabled`` (:class:`DisabledExternalReference`): always skipped (the
  rule is excluded from the score).
* ``package.module:ClassName``: another source, created like every plugin
  and validated against :class:`ExternalReferenceSource` at load time.

Privacy (FOG-6): a source receives the species and the stored H3 cell, never
the raw point. The GBIF adapter queries the boundary of the cell's ancestor
at :data:`GBIF_QUERY_RESOLUTION` (6, about 36 km^2) or coarser, so no
request sent to a third party can locate an observation more precisely than
the public map of a sensitive species does. Results never contain the cell.

Failures (FOG-4): timeouts, network errors, HTTP 429 and 5xx answers raise
:class:`ExternalReferenceUnavailableError` with a fixed message (and the
HTTP status), never the URL or the underlying exception text; the rule's
``retry`` policy then keeps the observation pending. Answers that retrying
cannot fix (other 4xx, redirects) skip the check and log a warning.
"""

from __future__ import annotations

import asyncio
import itertools
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Final, Protocol, cast, runtime_checkable

import h3
import httpx
import shapely
import structlog
from shapely.affinity import translate
from shapely.geometry import MultiPolygon, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient

from app.core import jsoncodec
from app.core.config import Settings
from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION
from app.modules.observations.enums import StepOutcome
from app.modules.observations.geo import cell_center, cell_resolution, cell_to_str, parent_cell
from app.modules.observations.verification.rules import (
    InvalidComponentError,
    PluginLoadError,
    RuleUnavailableError,
    ensure_json_safe,
    instantiate_plugin,
    is_import_path,
    is_unit_interval,
    require_coroutine_method,
    validate_identity,
)
from app.modules.species.service import SpeciesBrief

logger = structlog.get_logger(__name__)

MOCK_EXTERNAL_REFERENCE: Final = "mock"
GBIF_EXTERNAL_REFERENCE: Final = "gbif"
DISABLED_EXTERNAL_REFERENCE: Final = "disabled"

MOCK_MATCHED_SCORE: Final = 1.0
MOCK_INCONCLUSIVE_SCORE: Final = 0.5

# The GBIF taxon key of a species: ``external_refs["gbif_key"]``.
GBIF_TAXON_KEY_REF: Final = "gbif_key"
# Finest H3 resolution of the area sent to GBIF (privacy bound, see the module docstring).
GBIF_QUERY_RESOLUTION: Final = MAX_SENSITIVE_H3_RESOLUTION
GBIF_OCCURRENCE_SEARCH_PATH: Final = "/occurrence/search"
GBIF_USER_AGENT: Final = "circuif-verification/1"
# The search asks for the count only (limit=0); its answer is a few hundred bytes.
MAX_GBIF_RESPONSE_BYTES: Final = 64 * 1024
# Count -> score: no record in the cell is weak evidence against (GBIF
# coverage is incomplete), one record is a match, each doubling of the
# count adds confidence up to 1.0 (8 records or more).
GBIF_NO_RECORD_SCORE: Final = 0.3
GBIF_FIRST_RECORD_SCORE: Final = 0.7
GBIF_SCORE_PER_DOUBLING: Final = 0.1
# Decimal places of the WKT coordinates (about 0.1 m).
WKT_DECIMALS: Final = 6

_HTTP_OK: Final = 200
_HTTP_TOO_MANY_REQUESTS: Final = 429
_HTTP_SERVER_ERROR: Final = 500


class ExternalReferenceUnavailableError(RuleUnavailableError):
    """The external reference service is temporarily unavailable; retry later."""


# --- Value types -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class ExternalReferenceResult:
    """What an external source says about a species at a place.

    ``score`` is within ``[0, 1]``; a ``skipped`` result (source disabled,
    no taxon key, request rejected) has no score and no match. ``source`` is
    the adapter's name; ``details`` are plain JSON for the verification log
    and never contain the cell or coordinates.
    """

    matched: bool
    score: float | None
    source: str
    details: dict[str, Any] = field(default_factory=dict)
    skipped: bool = False

    def __post_init__(self) -> None:
        if self.skipped:
            if self.score is not None or self.matched:
                msg = "a skipped result has no score and no match"
                raise ValueError(msg)
        elif not is_unit_interval(self.score):
            msg = "score must be a finite number within [0, 1]"
            raise ValueError(msg)
        if not isinstance(self.source, str) or not self.source:
            msg = "source must be the adapter name"
            raise ValueError(msg)
        if not isinstance(self.details, dict):
            msg = "details must be a dict"
            raise TypeError(msg)
        ensure_json_safe(self.details)

    @classmethod
    def skip(cls, source: str, reason: str, **details: Any) -> ExternalReferenceResult:
        """A skipped result; ``reason`` is a fixed snake_case code."""
        return cls(
            matched=False,
            score=None,
            source=source,
            details={"reason": reason, **details},
            skipped=True,
        )

    @property
    def outcome(self) -> StepOutcome:
        """The log outcome: SKIPPED, PASSED when matched, else INCONCLUSIVE."""
        if self.skipped:
            return StepOutcome.SKIPPED
        return StepOutcome.PASSED if self.matched else StepOutcome.INCONCLUSIVE


@runtime_checkable
class ExternalReferenceSource(Protocol):
    """Cross-checks a species against an external database (see the module docstring).

    ``cell`` is the observation's stored H3 cell (int64); a source must not
    send anything finer than resolution :data:`GBIF_QUERY_RESOLUTION` to a
    third party.
    """

    @property
    def name(self) -> str: ...

    @property
    def version(self) -> str: ...

    async def lookup(self, species: SpeciesBrief, *, cell: int) -> ExternalReferenceResult: ...


# --- Mock and disabled -----------------------------------------------------------------------


class MockExternalReference:
    """Deterministic stand-in: a species with any external identifier is a match."""

    name = MOCK_EXTERNAL_REFERENCE
    version = "1"

    @classmethod
    def from_settings(cls, settings: Settings) -> MockExternalReference:
        return cls()

    async def lookup(self, species: SpeciesBrief, *, cell: int) -> ExternalReferenceResult:
        cell_resolution(cell)  # same input contract as the real sources
        refs = sorted(
            key for key, value in species.external_refs.items() if value not in (None, "")
        )
        if refs:
            return ExternalReferenceResult(
                matched=True, score=MOCK_MATCHED_SCORE, source=self.name, details={"refs": refs}
            )
        return ExternalReferenceResult(
            matched=False, score=MOCK_INCONCLUSIVE_SCORE, source=self.name, details={"refs": []}
        )


class DisabledExternalReference:
    """No external check: every lookup is skipped."""

    name = DISABLED_EXTERNAL_REFERENCE
    version = "1"

    @classmethod
    def from_settings(cls, settings: Settings) -> DisabledExternalReference:
        return cls()

    async def lookup(self, species: SpeciesBrief, *, cell: int) -> ExternalReferenceResult:
        cell_resolution(cell)
        return ExternalReferenceResult.skip(self.name, "disabled")


# --- GBIF ------------------------------------------------------------------------------------


def query_cell(cell: int, *, max_resolution: int = GBIF_QUERY_RESOLUTION) -> int:
    """The area an external query may use: ``cell`` coarsened to ``max_resolution``.

    A cell already at ``max_resolution`` or coarser is returned unchanged.
    ``max_resolution`` cannot be finer than :data:`GBIF_QUERY_RESOLUTION`.
    Raises :class:`ValueError` for an invalid cell.
    """
    if not 0 <= max_resolution <= GBIF_QUERY_RESOLUTION:
        msg = f"the query resolution must be within 0..{GBIF_QUERY_RESOLUTION}"
        raise ValueError(msg)
    return parent_cell(cell, max_resolution)


def _wrap_delta(delta: float) -> float:
    """``delta`` in degrees of longitude normalised to ``(-180, 180]``."""
    return delta - 360.0 * math.ceil((delta - 180.0) / 360.0)


def _unwrapped_longitudes(longitudes: list[float]) -> list[float]:
    """Longitudes made continuous along the ring (may leave ``[-180, 180]``)."""
    unwrapped = [longitudes[0]]
    for previous, current in itertools.pairwise(longitudes):
        unwrapped.append(unwrapped[-1] + _wrap_delta(current - previous))
    return unwrapped


def _polygons(geometry: BaseGeometry) -> list[Polygon]:
    """The polygons with an area among ``geometry``'s parts."""
    if isinstance(geometry, Polygon):
        return [geometry] if geometry.area > 0 else []
    parts = getattr(geometry, "geoms", ())
    return [part for item in parts for part in _polygons(item)]


def _counter_clockwise(geometry: Polygon | MultiPolygon) -> Polygon | MultiPolygon:
    if isinstance(geometry, Polygon):
        return orient(geometry, sign=1.0)
    return MultiPolygon([orient(part, sign=1.0) for part in geometry.geoms])


def cell_polygon_wkt(cell: int) -> str:
    """WKT (longitude latitude, WGS84) of the boundary of ``cell``.

    Rings are counter-clockwise, as the GBIF occurrence search requires. A
    cell crossing the antimeridian becomes a ``MULTIPOLYGON`` split at
    +/-180 degrees (a single ring would wrap around the globe); a cell
    containing a pole becomes the polar cap from its farthest boundary
    latitude to the pole (a ring around a pole has no lon/lat polygon).
    """
    boundary = [(float(lng), float(lat)) for lat, lng in h3.cell_to_boundary(cell_to_str(cell))]
    longitudes = [lng for lng, _ in boundary]
    latitudes = [lat for _, lat in boundary]
    unwrapped = _unwrapped_longitudes(longitudes)
    winding = unwrapped[-1] + _wrap_delta(longitudes[0] - longitudes[-1]) - unwrapped[0]
    geometry: Polygon | MultiPolygon
    if abs(winding) > 180.0:
        center_latitude, _ = cell_center(cell)
        if center_latitude > 0:
            geometry = box(-180.0, min(latitudes), 180.0, 90.0)
        else:
            geometry = box(-180.0, -90.0, 180.0, max(latitudes))
    elif min(unwrapped) >= -180.0 and max(unwrapped) <= 180.0:
        geometry = Polygon(boundary)
    else:
        ring = Polygon(list(zip(unwrapped, latitudes, strict=True)))
        parts: list[Polygon] = []
        for shift in (-360.0, 0.0, 360.0):
            window = box(-180.0 + shift, -90.0, 180.0 + shift, 90.0)
            parts.extend(_polygons(translate(ring.intersection(window), xoff=-shift)))
        geometry = MultiPolygon(parts)
    return str(shapely.to_wkt(_counter_clockwise(geometry), rounding_precision=WKT_DECIMALS))


def gbif_taxon_key(external_refs: Mapping[str, Any]) -> int | None:
    """The positive GBIF taxon key in ``external_refs["gbif_key"]`` (int or digit string)."""
    value = external_refs.get(GBIF_TAXON_KEY_REF)
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and value.isascii() and value.isdigit():
        value = int(value)
    if isinstance(value, int) and value > 0:
        return value
    return None


def occurrence_score(count: int) -> float:
    """The score of ``count`` GBIF records of the species in the queried area."""
    if count <= 0:
        return GBIF_NO_RECORD_SCORE
    return min(1.0, GBIF_FIRST_RECORD_SCORE + GBIF_SCORE_PER_DOUBLING * math.log2(count))


async def _read_capped(response: httpx.Response, limit: int) -> bytes:
    declared = response.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        msg = "GBIF response is too large"
        raise ExternalReferenceUnavailableError(msg)
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body.extend(chunk)
        if len(body) > limit:
            msg = "GBIF response is too large"
            raise ExternalReferenceUnavailableError(msg)
    return bytes(body)


def _parse_count(body: bytes) -> int:
    try:
        document = jsoncodec.loads(body)
    except jsoncodec.JSONDecodeError:
        document = None
    count = document.get("count") if isinstance(document, dict) else None
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        msg = "GBIF returned a malformed response"
        raise ExternalReferenceUnavailableError(msg)
    return count


class GbifExternalReference:
    """Occurrence records of the species in GBIF around the observation.

    Sends ``GET <base_url>/occurrence/search`` with the species' taxon key
    (``external_refs["gbif_key"]``), the WKT boundary of the observation's
    cell coarsened to ``query_resolution`` (at most 6) and ``limit=0`` (count
    only), and maps the record count to a score (:func:`occurrence_score`).
    A species without a valid taxon key is skipped without a request.

    The whole lookup is bounded by ``timeout_seconds`` (connect, read and
    the total time). Every lookup uses a fresh client, so nothing is bound
    to an event loop or inherited across a fork. ``transport`` replaces the
    network (tests use ``httpx.MockTransport``); it is closed with the
    client after each lookup.
    """

    name = GBIF_EXTERNAL_REFERENCE
    version = "1"

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float,
        query_resolution: int = GBIF_QUERY_RESOLUTION,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        try:
            url = httpx.URL(base_url)
        except httpx.InvalidURL:
            url = None
        if url is None or url.scheme not in {"http", "https"} or not url.host:
            msg = "the GBIF base URL must be an absolute http(s) URL"
            raise ValueError(msg)
        if not (math.isfinite(timeout_seconds) and timeout_seconds > 0):
            msg = "timeout_seconds must be a positive number"
            raise ValueError(msg)
        if not 0 <= query_resolution <= GBIF_QUERY_RESOLUTION:
            msg = f"query_resolution must be within 0..{GBIF_QUERY_RESOLUTION}"
            raise ValueError(msg)
        self.search_url = base_url.rstrip("/") + GBIF_OCCURRENCE_SEARCH_PATH
        self.timeout_seconds = float(timeout_seconds)
        self.query_resolution = query_resolution
        self._transport = transport

    @classmethod
    def from_settings(cls, settings: Settings) -> GbifExternalReference:
        return cls(
            base_url=settings.verification.gbif_base_url,
            timeout_seconds=settings.verification.external_timeout_seconds,
        )

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout_seconds),
            transport=self._transport,
            headers={"User-Agent": GBIF_USER_AGENT, "Accept": "application/json"},
            follow_redirects=False,
        )

    async def lookup(self, species: SpeciesBrief, *, cell: int) -> ExternalReferenceResult:
        area = query_cell(cell, max_resolution=self.query_resolution)
        taxon_key = gbif_taxon_key(species.external_refs)
        if taxon_key is None:
            reason = (
                "invalid_taxon_key"
                if GBIF_TAXON_KEY_REF in species.external_refs
                else "no_taxon_key"
            )
            return ExternalReferenceResult.skip(self.name, reason)
        params = {
            "taxonKey": str(taxon_key),
            "geometry": cell_polygon_wkt(area),
            "occurrenceStatus": "PRESENT",
            "hasGeospatialIssue": "false",
            "limit": "0",
        }
        status, body = await self._search(params)
        if status == _HTTP_TOO_MANY_REQUESTS or status >= _HTTP_SERVER_ERROR:
            logger.warning("gbif_unavailable", cause="status", status_code=status)
            msg = "GBIF is unavailable"
            raise ExternalReferenceUnavailableError(msg, status_code=status)
        if status != _HTTP_OK:
            logger.warning("gbif_request_rejected", status_code=status)
            return ExternalReferenceResult.skip(self.name, "unexpected_status", http_status=status)
        count = _parse_count(body)
        return ExternalReferenceResult(
            matched=count > 0,
            score=occurrence_score(count),
            source=self.name,
            details={
                "taxon_key": taxon_key,
                "occurrences": count,
                "query_resolution": cell_resolution(area),
            },
        )

    async def _search(self, params: Mapping[str, str]) -> tuple[int, bytes]:
        """``(status, body)`` of the search; the body is read only for a 200 answer."""
        try:
            async with (
                asyncio.timeout(self.timeout_seconds),
                self._client() as client,
                client.stream("GET", self.search_url, params=params) as response,
            ):
                if response.status_code != _HTTP_OK:
                    return response.status_code, b""
                return response.status_code, await _read_capped(response, MAX_GBIF_RESPONSE_BYTES)
        except (TimeoutError, httpx.TimeoutException) as exc:
            logger.warning("gbif_unavailable", cause="timeout", error_type=type(exc).__name__)
            msg = "GBIF request timed out"
            raise ExternalReferenceUnavailableError(msg) from None
        except httpx.HTTPError as exc:
            logger.warning("gbif_unavailable", cause="transport", error_type=type(exc).__name__)
            msg = "GBIF request failed"
            raise ExternalReferenceUnavailableError(msg) from None


# --- Loading ---------------------------------------------------------------------------------

BUILTIN_EXTERNAL_REFERENCES: Final[Mapping[str, Callable[[Settings], ExternalReferenceSource]]] = (
    MappingProxyType(
        {
            MOCK_EXTERNAL_REFERENCE: MockExternalReference.from_settings,
            GBIF_EXTERNAL_REFERENCE: GbifExternalReference.from_settings,
            DISABLED_EXTERNAL_REFERENCE: DisabledExternalReference.from_settings,
        }
    )
)


def validate_external_reference(source: object) -> ExternalReferenceSource:
    """Return ``source`` if it satisfies :class:`ExternalReferenceSource`, else raise
    :class:`~app.modules.observations.verification.rules.InvalidComponentError`."""
    validate_identity(source, kind="external reference")
    require_coroutine_method(source, "lookup", kind="external reference")
    return cast(ExternalReferenceSource, source)


def load_external_reference(settings: Settings) -> ExternalReferenceSource:
    """The source selected by ``verification.external_reference``.

    ``"mock"``, ``"gbif"``, ``"disabled"`` or ``package.module:ClassName``;
    anything else, an import failure or an object that does not satisfy
    :class:`ExternalReferenceSource` raises
    :class:`~app.modules.observations.verification.rules.PluginLoadError`.
    Workers call it once per process at start-up.
    """
    spec = settings.verification.external_reference
    builtin = BUILTIN_EXTERNAL_REFERENCES.get(spec)
    if builtin is not None:
        try:
            return builtin(settings)
        except ValueError as exc:
            msg = f"invalid configuration of the {spec!r} external reference: {exc}"
            raise PluginLoadError(msg) from exc
    if not is_import_path(spec):
        known = ", ".join(repr(name) for name in BUILTIN_EXTERNAL_REFERENCES)
        msg = (
            f"unknown verification.external_reference {spec!r}: "
            f"expected {known} or 'package.module:ClassName'"
        )
        raise PluginLoadError(msg)
    source = instantiate_plugin(spec, settings)
    try:
        return validate_external_reference(source)
    except InvalidComponentError as exc:
        msg = f"{spec!r} is not a valid external reference: {exc}"
        raise PluginLoadError(msg) from exc
