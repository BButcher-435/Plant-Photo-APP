"""``DecodedTiles``: a process keeps the decoded rows of the cached point tiles."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import h3

from app.core import jsoncodec
from app.modules.map.service import DecodedTiles, encode_point
from app.modules.observations.service import MapPointRow


def _rows(count: int) -> list[MapPointRow]:
    return [
        MapPointRow(
            observation_id=uuid.uuid4(),
            species_id=uuid.uuid4(),
            category_code="flower",
            latitude=38.5 + index / 1000,
            longitude=27.4 + index / 1000,
            observed_at=datetime(2026, 5, 1, 12, index, tzinfo=UTC),
            media_id=uuid.uuid4(),
        )
        for index in range(count)
    ]


def _raw(rows: list[MapPointRow]) -> bytes:
    return jsoncodec.dumps([encode_point(row) for row in rows])


def test_the_same_document_is_decoded_once() -> None:
    tiles = DecodedTiles(row_budget=100)
    rows = _rows(5)
    raw = _raw(rows)

    first = tiles.get(raw)
    again = tiles.get(bytes(raw))  # an equal document read again from Redis

    assert first is not None
    assert again is first
    assert list(first.rows) == rows


def test_another_document_is_another_tile() -> None:
    tiles = DecodedTiles(row_budget=100)
    first = tiles.get(_raw(_rows(2)))
    other_rows = _rows(3)
    other = tiles.get(_raw(other_rows))

    assert other is not None
    assert other is not first
    assert list(other.rows) == other_rows


def test_malformed_documents_decode_to_none() -> None:
    tiles = DecodedTiles(row_budget=100)

    assert tiles.get(b"not json") is None
    assert tiles.get(b'{"a": 1}') is None
    assert tiles.get(b'[["broken"]]') is None


def test_the_row_budget_drops_the_least_recently_used_tiles() -> None:
    tiles = DecodedTiles(row_budget=6)
    first_raw, second_raw, third_raw = (_raw(_rows(3)) for _ in range(3))
    first = tiles.get(first_raw)
    tiles.get(second_raw)
    tiles.get(first_raw)  # used again: the second tile is now the oldest
    tiles.get(third_raw)

    assert tiles.get(first_raw) is first
    assert tiles.get(second_raw) is not None  # decoded again, evicting another one


def test_cells_are_computed_once_per_resolution() -> None:
    tiles = DecodedTiles(row_budget=100)
    rows = _rows(4)
    tile = tiles.get(_raw(rows))
    assert tile is not None

    cells = tile.cells(8)

    assert cells == tuple(h3.latlng_to_cell(row.latitude, row.longitude, 8) for row in rows)
    assert tile.cells(8) is cells
    assert tile.cells(9) == tuple(h3.latlng_to_cell(row.latitude, row.longitude, 9) for row in rows)
