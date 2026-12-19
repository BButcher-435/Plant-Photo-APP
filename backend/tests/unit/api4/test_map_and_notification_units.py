"""Pure parts of the map additions (16.3) and of the notification references (16.8)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import h3
import pytest

from app.core import jsoncodec
from app.core.enums import LocationVisibility
from app.core.geo import BBox
from app.core.public_read import FEED_READ_LIMITER, MAP_READ_LIMITER, PUBLIC_READ_LIMITER
from app.modules.map import service as map_service
from app.modules.map.service import DecodedTiles, HeatmapQuery, decode_point, encode_point
from app.modules.notifications.consumers import announcement_drafts
from app.modules.notifications.enums import NotificationKind
from app.modules.notifications.router import (
    ANNOUNCEMENT_REF_KEY,
    BADGE_REF_KEY,
    CONTEST_REF_KEY,
    SPECIES_REF_KEY,
    _payload_id,
)
from app.modules.observations.service import MapPointRow

SPIL_CELL = h3.latlng_to_cell(38.6101, 27.4512, 7)


def _row(*, visibility: LocationVisibility, cell: str | None) -> MapPointRow:
    latitude, longitude = h3.cell_to_latlng(SPIL_CELL)
    return MapPointRow(
        observation_id=uuid.uuid4(),
        species_id=uuid.uuid4(),
        category_code="flower",
        latitude=latitude,
        longitude=longitude,
        observed_at=datetime(2026, 4, 12, 9, 30, tzinfo=UTC),
        media_id=uuid.uuid4(),
        location_visibility=visibility,
        cell=cell,
    )


@pytest.mark.parametrize(
    ("visibility", "cell"),
    [(LocationVisibility.GENERALIZED, SPIL_CELL), (LocationVisibility.EXACT, None)],
)
def test_points_keep_their_location_fields_through_the_tile_cache(
    visibility: LocationVisibility, cell: str | None
) -> None:
    row = _row(visibility=visibility, cell=cell)

    assert decode_point(jsoncodec.loads(jsoncodec.dumps(encode_point(row)))) == row


def test_points_cached_before_the_location_fields_are_misses() -> None:
    row = _row(visibility=LocationVisibility.EXACT, cell=None)
    legacy = encode_point(row)[:7]

    with pytest.raises(ValueError, match="not enough values"):
        decode_point(legacy)
    assert DecodedTiles(row_budget=10).get(jsoncodec.dumps([legacy])) is None


def test_the_sensitivity_filter_is_part_of_the_heatmap_tile_key() -> None:
    bbox = BBox(min_lon=27.2, min_lat=38.45, max_lon=27.8, max_lat=38.8)
    keys = {
        sensitivity: map_service._heatmap_tile_key(
            5, "85283473fffffff", HeatmapQuery(bbox=bbox, resolution=5, sensitivity=sensitivity)
        )
        for sensitivity in ("all", "sensitive", "non_sensitive")
    }

    assert len(set(keys.values())) == 3
    assert HeatmapQuery(bbox=bbox, resolution=5).sensitivity == "all"


def test_map_and_feed_reads_count_in_separate_windows() -> None:
    assert len({MAP_READ_LIMITER, FEED_READ_LIMITER, PUBLIC_READ_LIMITER}) == 3
    assert (MAP_READ_LIMITER, FEED_READ_LIMITER) == ("map-read", "feed-read")


@pytest.mark.parametrize(
    ("payload", "key", "expected"),
    [
        ({"species_id": "0193b7c4-0000-7000-8000-000000000001"}, SPECIES_REF_KEY, True),
        ({"badge_id": "0193b7c4-0000-7000-8000-000000000002"}, BADGE_REF_KEY, True),
        ({"contest_id": None}, CONTEST_REF_KEY, False),
        ({"contest_id": "not-a-uuid"}, CONTEST_REF_KEY, False),
        ({"announcement_id": 7}, ANNOUNCEMENT_REF_KEY, False),
        ({}, ANNOUNCEMENT_REF_KEY, False),
    ],
)
def test_references_are_read_from_payload_ids_only(
    payload: dict[str, object], key: str, expected: bool
) -> None:
    found = _payload_id(payload, key)

    assert (found is not None) is expected
    if expected:
        assert str(found) == payload[key]


def test_announcement_notifications_are_deduplicated_per_announcement() -> None:
    announcement_id = uuid.uuid4()
    users = [uuid.uuid4(), uuid.uuid4()]

    drafts = announcement_drafts(announcement_id, users)

    assert [draft.user_id for draft in drafts] == users
    assert {draft.kind for draft in drafts} == {NotificationKind.ANNOUNCEMENT}
    assert {draft.dedupe_key for draft in drafts} == {f"announcement:{announcement_id}"}
    assert [draft.payload for draft in drafts] == [{"announcement_id": str(announcement_id)}] * 2
    assert {draft.actor_id for draft in drafts} == {None}
    assert announcement_drafts(announcement_id, []) == []
