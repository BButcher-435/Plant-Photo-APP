"""External references: result type, mock, disabled, the GBIF adapter and the loader.

The GBIF adapter runs against ``httpx.MockTransport``: no request ever leaves
the process. The privacy tests check that GBIF only ever receives the
boundary of an H3 cell at resolution 6 or coarser, never the raw point.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import AsyncIterator, Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

import h3
import httpx
import pytest
from shapely import wkt
from shapely.geometry import MultiPolygon, Point, Polygon

from app.core import jsoncodec
from app.core.config import Settings
from app.modules.observations.enums import StepOutcome
from app.modules.observations.geo import latlng_to_cell
from app.modules.observations.verification import external
from app.modules.observations.verification.external import (
    DisabledExternalReference,
    ExternalReferenceResult,
    ExternalReferenceSource,
    ExternalReferenceUnavailableError,
    GbifExternalReference,
    MockExternalReference,
    cell_polygon_wkt,
    gbif_taxon_key,
    load_external_reference,
    occurrence_score,
    query_cell,
    validate_external_reference,
)
from app.modules.observations.verification.rules import (
    PluginLoadError,
    RuleUnavailableError,
    error_text,
)
from tests.logs import capture_module_logs
from tests.unit.observations.verification.helpers import (
    RAW_CELL,
    RAW_LATITUDE,
    RAW_LONGITUDE,
    species_brief,
)

BASE_URL = "https://gbif.test/v1"
TAXON_KEY = 3033830
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")

Handler = Callable[[httpx.Request], Any]


def _cell(resolution: int) -> int:
    return latlng_to_cell(RAW_LATITUDE, RAW_LONGITUDE, resolution)


def _gbif(
    handler: Handler, *, timeout_seconds: float = 3.0, **kwargs: Any
) -> GbifExternalReference:
    return GbifExternalReference(
        base_url=BASE_URL,
        timeout_seconds=timeout_seconds,
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


class Recorder:
    """A transport handler answering a fixed count and recording every request."""

    def __init__(self, count: int = 5) -> None:
        self.count = count
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json={"offset": 0, "limit": 0, "count": self.count})

    @property
    def params(self) -> dict[str, list[str]]:
        assert len(self.requests) == 1
        return parse_qs(urlsplit(str(self.requests[0].url)).query)


def _forbid_requests(request: httpx.Request) -> httpx.Response:
    msg = "no request may be sent"
    raise AssertionError(msg)


def _with_verification(settings: Settings, **changes: object) -> Settings:
    return settings.model_copy(
        update={"verification": settings.verification.model_copy(update=changes)}
    )


# --- ExternalReferenceResult -----------------------------------------------------------------


def test_result_outcomes() -> None:
    matched = ExternalReferenceResult(matched=True, score=1.0, source="mock")
    unmatched = ExternalReferenceResult(matched=False, score=0.3, source="gbif")
    skipped = ExternalReferenceResult.skip("disabled", "disabled", note="off")

    assert matched.outcome is StepOutcome.PASSED
    assert unmatched.outcome is StepOutcome.INCONCLUSIVE
    assert skipped.outcome is StepOutcome.SKIPPED
    assert (skipped.matched, skipped.score) == (False, None)
    assert skipped.details == {"reason": "disabled", "note": "off"}


@pytest.mark.parametrize(
    "arguments",
    [
        {"matched": True, "score": None, "source": "x"},
        {"matched": True, "score": 1.5, "source": "x"},
        {"matched": False, "score": float("nan"), "source": "x"},
        {"matched": False, "score": 0.5, "source": "x", "skipped": True},
        {"matched": True, "score": None, "source": "x", "skipped": True},
        {"matched": True, "score": 0.5, "source": ""},
    ],
)
def test_result_validation(arguments: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match=r"score|source"):
        ExternalReferenceResult(**arguments)


def test_result_details_must_be_plain_json() -> None:
    with pytest.raises(TypeError, match="details"):
        ExternalReferenceResult(matched=True, score=1.0, source="x", details={"cell": {1, 2}})


# --- Mock and disabled -----------------------------------------------------------------------


async def test_mock_matches_species_with_external_identifiers() -> None:
    result = await MockExternalReference().lookup(
        species_brief(external_refs={"gbif_key": TAXON_KEY, "wikidata": "Q148982"}), cell=RAW_CELL
    )

    assert (result.matched, result.score, result.source) == (True, 1.0, "mock")
    assert result.details == {"refs": ["gbif_key", "wikidata"]}
    assert result.outcome is StepOutcome.PASSED


@pytest.mark.parametrize("refs", [{}, {"gbif_key": None}, {"gbif_key": ""}])
async def test_mock_is_inconclusive_without_identifiers(refs: dict[str, Any]) -> None:
    result = await MockExternalReference().lookup(species_brief(external_refs=refs), cell=RAW_CELL)

    assert (result.matched, result.score) == (False, 0.5)
    assert result.outcome is StepOutcome.INCONCLUSIVE
    assert result.details == {"refs": []}


async def test_disabled_source_always_skips() -> None:
    result = await DisabledExternalReference().lookup(species_brief(), cell=RAW_CELL)

    assert result.outcome is StepOutcome.SKIPPED
    assert (result.source, result.details) == ("disabled", {"reason": "disabled"})


@pytest.mark.parametrize("source", [MockExternalReference(), DisabledExternalReference()])
async def test_every_source_requires_an_h3_cell(source: ExternalReferenceSource) -> None:
    with pytest.raises(ValueError, match="H3 cell"):
        await source.lookup(species_brief(), cell=12345)


def test_builtin_sources_satisfy_the_protocol() -> None:
    sources: list[ExternalReferenceSource] = [
        MockExternalReference(),
        DisabledExternalReference(),
        _gbif(_forbid_requests),
    ]

    for source in sources:
        assert validate_external_reference(source) is source
        assert isinstance(source, ExternalReferenceSource)
    assert [source.name for source in sources] == ["mock", "disabled", "gbif"]


# --- Query area ------------------------------------------------------------------------------


@pytest.mark.parametrize("resolution", [6, 7, 9, 12, 15])
def test_query_cell_is_never_finer_than_resolution_six(resolution: int) -> None:
    area = query_cell(_cell(resolution))

    assert area == _cell(6)
    assert h3.get_resolution(h3.int_to_str(area)) == 6


@pytest.mark.parametrize("resolution", [0, 3, 5])
def test_query_cell_keeps_coarser_cells(resolution: int) -> None:
    assert query_cell(_cell(resolution)) == _cell(resolution)
    assert query_cell(_cell(9), max_resolution=resolution) == _cell(resolution)


def test_query_resolution_cannot_be_finer_than_six() -> None:
    with pytest.raises(ValueError, match=r"0\.\.6"):
        query_cell(_cell(9), max_resolution=7)
    with pytest.raises(ValueError, match="H3 cell"):
        query_cell(-1)


def test_cell_polygon_is_the_counter_clockwise_cell_boundary() -> None:
    cell = _cell(6)

    polygon = wkt.loads(cell_polygon_wkt(cell))

    assert isinstance(polygon, Polygon)
    assert polygon.exterior.is_ccw
    vertices = [(lng, lat) for lat, lng in h3.cell_to_boundary(h3.int_to_str(cell))]
    ring = list(polygon.exterior.coords)[:-1]
    assert len(ring) == len(vertices)
    for x, y in ring:
        assert min(abs(x - lng) + abs(y - lat) for lng, lat in vertices) < 2e-6
    assert polygon.symmetric_difference(Polygon(vertices)).area < 1e-4 * polygon.area
    assert polygon.contains(Point(RAW_LONGITUDE, RAW_LATITUDE))


def _antimeridian_cell() -> str:
    for latitude in (-16.5, 0.0, 10.0, 52.0, 65.0):
        cell = h3.latlng_to_cell(latitude, 180.0, 6)
        longitudes = [lng for _, lng in h3.cell_to_boundary(cell)]
        if max(longitudes) - min(longitudes) > 180:
            return str(cell)
    pytest.fail("no res-6 cell crossing the antimeridian found")


def test_cells_crossing_the_antimeridian_are_split() -> None:
    cell = _antimeridian_cell()

    geometry = wkt.loads(cell_polygon_wkt(h3.str_to_int(cell)))

    assert isinstance(geometry, MultiPolygon)
    assert len(geometry.geoms) == 2
    assert all(part.exterior.is_ccw for part in geometry.geoms)
    min_x, _, max_x, _ = geometry.bounds
    assert (min_x, max_x) == (-180.0, 180.0)
    unwrapped = Polygon(
        [(lng + 360 if lng < 0 else lng, lat) for lat, lng in h3.cell_to_boundary(cell)]
    )
    assert geometry.area == pytest.approx(unwrapped.area, rel=1e-4)
    assert geometry.area < 0.01


@pytest.mark.parametrize(("latitude", "expected_y"), [(90.0, 90.0), (-90.0, -90.0)])
def test_cells_containing_a_pole_become_the_polar_cap(latitude: float, expected_y: float) -> None:
    cell = h3.latlng_to_cell(latitude, 0.0, 6)
    boundary_latitudes = [lat for lat, _ in h3.cell_to_boundary(cell)]

    geometry = wkt.loads(cell_polygon_wkt(h3.str_to_int(cell)))

    assert isinstance(geometry, Polygon)
    assert geometry.exterior.is_ccw
    min_x, min_y, max_x, max_y = geometry.bounds
    assert (min_x, max_x) == (-180.0, 180.0)
    if expected_y > 0:
        assert (min_y, max_y) == (pytest.approx(min(boundary_latitudes), abs=1e-6), 90.0)
    else:
        assert (min_y, max_y) == (-90.0, pytest.approx(max(boundary_latitudes), abs=1e-6))


# --- Taxon key and score ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("refs", "expected"),
    [
        ({"gbif_key": TAXON_KEY}, TAXON_KEY),
        ({"gbif_key": "3033830"}, TAXON_KEY),
        ({"gbif_key": 0}, None),
        ({"gbif_key": -5}, None),
        ({"gbif_key": True}, None),
        ({"gbif_key": 3033830.0}, None),
        ({"gbif_key": "30x"}, None),
        ({"gbif_key": "٣٤"}, None),
        ({"gbif_key": None}, None),
        ({"gbif": TAXON_KEY}, None),
        ({}, None),
    ],
)
def test_gbif_taxon_key(refs: dict[str, Any], expected: int | None) -> None:
    assert gbif_taxon_key(refs) == expected


def test_occurrence_score_grows_with_the_record_count() -> None:
    scores = [occurrence_score(count) for count in (0, 1, 2, 4, 8, 16, 10_000)]

    assert scores[:5] == pytest.approx([0.3, 0.7, 0.8, 0.9, 1.0])
    assert scores[5:] == [1.0, 1.0]
    assert scores == sorted(scores)


# --- GBIF: request and privacy ---------------------------------------------------------------


@pytest.mark.parametrize("resolution", [6, 7, 9, 12])
async def test_gbif_queries_the_resolution_six_cell_and_never_the_raw_point(
    resolution: int,
) -> None:
    recorder = Recorder(count=5)

    result = await _gbif(recorder).lookup(species_brief(), cell=_cell(resolution))

    request = recorder.requests[0]
    assert request.method == "GET"
    assert (request.url.host, request.url.path) == ("gbif.test", "/v1/occurrence/search")
    params = recorder.params
    assert params == {
        "taxonKey": [str(TAXON_KEY)],
        "geometry": [cell_polygon_wkt(_cell(6))],
        "occurrenceStatus": ["PRESENT"],
        "hasGeospatialIssue": ["false"],
        "limit": ["0"],
    }
    area = wkt.loads(params["geometry"][0])
    assert area.contains(Point(RAW_LONGITUDE, RAW_LATITUDE))
    cell_area = Polygon(
        [(lng, lat) for lat, lng in h3.cell_to_boundary(h3.int_to_str(_cell(6)))]
    ).area
    assert area.area == pytest.approx(cell_area, rel=1e-4)
    url = str(request.url)
    for number in _NUMBER.findall(params["geometry"][0]):
        assert abs(float(number) - RAW_LATITUDE) > 0.0005
        assert abs(float(number) - RAW_LONGITUDE) > 0.0005
    assert f"{RAW_LATITUDE:.3f}" not in url
    assert f"{RAW_LONGITUDE:.3f}" not in url
    assert result.details["query_resolution"] == 6


async def test_gbif_keeps_a_coarser_cell() -> None:
    recorder = Recorder()

    result = await _gbif(recorder).lookup(species_brief(), cell=_cell(5))

    assert recorder.params["geometry"] == [cell_polygon_wkt(_cell(5))]
    assert result.details["query_resolution"] == 5


async def test_gbif_query_resolution_can_be_coarser() -> None:
    recorder = Recorder()

    result = await _gbif(recorder, query_resolution=4).lookup(species_brief(), cell=_cell(7))

    assert recorder.params["geometry"] == [cell_polygon_wkt(_cell(4))]
    assert result.details["query_resolution"] == 4


async def test_gbif_sends_a_generic_client_identity_and_the_configured_timeout() -> None:
    recorder = Recorder()

    await _gbif(recorder, timeout_seconds=1.5).lookup(species_brief(), cell=RAW_CELL)

    request = recorder.requests[0]
    assert request.headers["user-agent"] == external.GBIF_USER_AGENT
    assert request.headers["accept"] == "application/json"
    assert request.extensions["timeout"] == {
        "connect": 1.5,
        "read": 1.5,
        "write": 1.5,
        "pool": 1.5,
    }


async def test_gbif_maps_records_to_a_match() -> None:
    result = await _gbif(Recorder(count=8)).lookup(species_brief(), cell=RAW_CELL)

    assert (result.matched, result.score, result.source) == (True, 1.0, "gbif")
    assert result.outcome is StepOutcome.PASSED
    assert result.details == {"taxon_key": TAXON_KEY, "occurrences": 8, "query_resolution": 6}


async def test_gbif_without_records_is_inconclusive() -> None:
    result = await _gbif(Recorder(count=0)).lookup(species_brief(), cell=RAW_CELL)

    assert (result.matched, result.score) == (False, 0.3)
    assert result.outcome is StepOutcome.INCONCLUSIVE


async def test_gbif_accepts_a_taxon_key_stored_as_digits() -> None:
    recorder = Recorder()

    await _gbif(recorder).lookup(
        species_brief(external_refs={"gbif_key": "3033830"}), cell=RAW_CELL
    )

    assert recorder.params["taxonKey"] == [str(TAXON_KEY)]


@pytest.mark.parametrize(
    ("refs", "reason"),
    [
        ({}, "no_taxon_key"),
        ({"wikidata": "Q1"}, "no_taxon_key"),
        ({"gbif_key": "x"}, "invalid_taxon_key"),
    ],
)
async def test_gbif_skips_species_without_a_valid_taxon_key(
    refs: dict[str, Any], reason: str
) -> None:
    result = await _gbif(_forbid_requests).lookup(species_brief(external_refs=refs), cell=RAW_CELL)

    assert result.outcome is StepOutcome.SKIPPED
    assert result.details == {"reason": reason}


async def test_gbif_validates_the_cell_before_anything_else() -> None:
    with pytest.raises(ValueError, match="H3 cell"):
        await _gbif(_forbid_requests).lookup(species_brief(), cell=0)


# --- GBIF: failures --------------------------------------------------------------------------


def _assert_no_request_details(error: BaseException) -> None:
    text = f"{error} {error_text(error)}"
    for fragment in ("gbif.test", "http://", "https://", "POLYGON", "geometry", "taxonKey"):
        assert fragment not in text
    assert error.__cause__ is None


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
async def test_gbif_overload_and_server_errors_are_outages(status: int) -> None:
    source = _gbif(lambda request: httpx.Response(status, text="upstream says no"))

    with (
        capture_module_logs(external) as logs,
        pytest.raises(ExternalReferenceUnavailableError) as caught,
    ):
        await source.lookup(species_brief(), cell=RAW_CELL)

    error = caught.value
    assert isinstance(error, RuleUnavailableError)
    assert error.status_code == status
    assert error_text(error) == (
        f"ExternalReferenceUnavailableError: GBIF is unavailable (HTTP {status})"
    )
    _assert_no_request_details(error)
    assert logs == [
        {
            "event": "gbif_unavailable",
            "cause": "status",
            "status_code": status,
            "log_level": "warning",
        }
    ]


@pytest.mark.parametrize(
    "exception", [httpx.ConnectTimeout, httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout]
)
async def test_gbif_timeouts_are_outages(exception: type[httpx.TimeoutException]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exception(f"timed out sending {request.url}", request=request)

    with (
        capture_module_logs(external) as logs,
        pytest.raises(ExternalReferenceUnavailableError) as caught,
    ):
        await _gbif(handler).lookup(species_brief(), cell=RAW_CELL)

    assert str(caught.value) == "GBIF request timed out"
    assert caught.value.__suppress_context__
    _assert_no_request_details(caught.value)
    assert logs[0]["error_type"] == exception.__name__
    assert all("url" not in entry for entry in logs)


@pytest.mark.parametrize(
    "exception", [httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError, httpx.ProxyError]
)
async def test_gbif_network_errors_are_outages(exception: type[httpx.TransportError]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exception(f"failed to reach {request.url}", request=request)

    with pytest.raises(ExternalReferenceUnavailableError) as caught:
        await _gbif(handler).lookup(species_brief(), cell=RAW_CELL)

    assert str(caught.value) == "GBIF request failed"
    assert caught.value.__suppress_context__
    _assert_no_request_details(caught.value)


async def test_gbif_lookups_are_bounded_by_the_timeout() -> None:
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200, json={"count": 1})

    started = time.perf_counter()
    with pytest.raises(ExternalReferenceUnavailableError, match="timed out"):
        await _gbif(slow, timeout_seconds=0.05).lookup(species_brief(), cell=RAW_CELL)

    assert time.perf_counter() - started < 2.0


async def test_gbif_slow_streams_are_bounded_by_the_timeout() -> None:
    async def trickle() -> AsyncIterator[bytes]:
        yield b'{"count":'
        await asyncio.sleep(5)
        yield b" 1}"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=trickle())

    with pytest.raises(ExternalReferenceUnavailableError, match="timed out"):
        await _gbif(handler, timeout_seconds=0.05).lookup(species_brief(), cell=RAW_CELL)


@pytest.mark.parametrize("status", [301, 302, 400, 401, 403, 404, 204])
async def test_gbif_answers_retrying_cannot_fix_skip_the_check(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"location": "https://elsewhere.test/"} if 300 <= status < 400 else {}
        return httpx.Response(status, headers=headers)

    with capture_module_logs(external) as logs:
        result = await _gbif(handler).lookup(species_brief(), cell=RAW_CELL)

    assert result.outcome is StepOutcome.SKIPPED
    assert result.details == {"reason": "unexpected_status", "http_status": status}
    assert logs == [
        {"event": "gbif_request_rejected", "status_code": status, "log_level": "warning"}
    ]


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        b"{}",
        b'{"count": -1}',
        b'{"count": "5"}',
        b'{"count": true}',
        b'{"count": 1e999}',
        # Beyond the interpreter's integer digit limit (4300 digits).
        b'{"count": ' + b"1" * 5000 + b"}",
    ],
)
async def test_gbif_malformed_answers_are_outages(body: bytes) -> None:
    source = _gbif(lambda request: httpx.Response(200, content=body))

    with pytest.raises(ExternalReferenceUnavailableError, match="malformed response"):
        await source.lookup(species_brief(), cell=RAW_CELL)


async def test_gbif_oversized_answers_are_refused() -> None:
    limit = external.MAX_GBIF_RESPONSE_BYTES
    padding = b" " * limit

    async def chunked() -> AsyncIterator[bytes]:
        yield b'{"count": 1,'
        yield b'"padding": "' + padding + b'"}'

    declared = _gbif(lambda request: httpx.Response(200, content=b'{"count": 1}' + padding))
    streamed = _gbif(lambda request: httpx.Response(200, content=chunked()))

    for source in (declared, streamed):
        with pytest.raises(ExternalReferenceUnavailableError, match="too large"):
            await source.lookup(species_brief(), cell=RAW_CELL)


async def test_gbif_reads_answers_up_to_the_limit() -> None:
    body = jsoncodec.dumps({"count": 3, "results": []})

    result = await _gbif(lambda request: httpx.Response(200, content=body)).lookup(
        species_brief(), cell=RAW_CELL
    )

    assert result.details["occurrences"] == 3


# --- GBIF: configuration ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "base_url", ["ftp://api.gbif.org/v1", "api.gbif.org/v1", "", "https://", "http://[::1"]
)
def test_gbif_base_url_must_be_absolute_http(base_url: str) -> None:
    with pytest.raises(ValueError, match="absolute http"):
        GbifExternalReference(base_url=base_url, timeout_seconds=3.0)


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_gbif_timeout_must_be_positive(timeout: float) -> None:
    with pytest.raises(ValueError, match="timeout"):
        GbifExternalReference(base_url=BASE_URL, timeout_seconds=timeout)


def test_gbif_query_resolution_is_bounded() -> None:
    with pytest.raises(ValueError, match="query_resolution"):
        GbifExternalReference(base_url=BASE_URL, timeout_seconds=3.0, query_resolution=7)


def test_gbif_search_url_tolerates_a_trailing_slash() -> None:
    source = GbifExternalReference(base_url="https://api.gbif.org/v1/", timeout_seconds=3.0)

    assert source.search_url == "https://api.gbif.org/v1/occurrence/search"


# --- Loading ---------------------------------------------------------------------------------


def test_load_external_reference_builtins(settings: Settings) -> None:
    gbif = load_external_reference(
        _with_verification(
            settings,
            external_reference="gbif",
            gbif_base_url="https://gbif.example.org/v1",
            external_timeout_seconds=2.5,
        )
    )

    assert isinstance(gbif, GbifExternalReference)
    assert gbif.search_url == "https://gbif.example.org/v1/occurrence/search"
    assert gbif.timeout_seconds == 2.5
    assert gbif.query_resolution == 6
    assert isinstance(load_external_reference(settings), MockExternalReference)
    assert isinstance(
        load_external_reference(_with_verification(settings, external_reference="disabled")),
        DisabledExternalReference,
    )


def test_load_external_reference_reports_invalid_gbif_settings(settings: Settings) -> None:
    configured = _with_verification(settings, external_reference="gbif", gbif_base_url="gbif")

    with pytest.raises(PluginLoadError, match="'gbif' external reference"):
        load_external_reference(configured)


@pytest.mark.parametrize("spec", ["GBIF", "inaturalist", "", "disabled "])
def test_load_external_reference_refuses_unknown_names(settings: Settings, spec: str) -> None:
    with pytest.raises(PluginLoadError, match=r"unknown verification\.external_reference"):
        load_external_reference(_with_verification(settings, external_reference=spec))
