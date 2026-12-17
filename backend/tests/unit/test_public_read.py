"""``app.core.public_read``: the ``near`` cell, the map viewport and the limiter key."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime
from typing import Any

import h3
import pytest
from starlette.requests import Request

from app.core.enums import UserRole
from app.core.geo import BBox, PublicPoint
from app.core.public_read import (
    InvalidBBoxError,
    InvalidCellError,
    parse_bbox,
    parse_near,
    public_read_identifier,
)
from app.modules.auth.dependencies import Principal

SPIL = (38.6101, 27.4512)


def _cell(resolution: int) -> str:
    return str(h3.latlng_to_cell(*SPIL, resolution))


def _request(client: Any = ("10.1.2.3", 4567)) -> Request:
    return Request({"type": "http", "method": "GET", "path": "/", "headers": [], "client": client})


@pytest.mark.parametrize("resolution", [5, 6, 7])
def test_near_is_the_centre_of_a_res_5_to_7_cell(resolution: int) -> None:
    cell = _cell(resolution)
    latitude, longitude = h3.cell_to_latlng(cell)

    assert parse_near(cell) == PublicPoint(latitude, longitude)
    assert parse_near(cell.upper()) == PublicPoint(latitude, longitude)


@pytest.mark.parametrize(
    "value",
    [
        _cell(4),
        _cell(8),
        _cell(15),
        "",
        "not-a-cell",
        "8a1fb46622dffff0",
        "0" * 15,
        "86" + "f" * 30,
        "38.6101,27.4512",
    ],
)
def test_anything_else_is_an_invalid_cell(value: str) -> None:
    with pytest.raises(InvalidCellError) as caught:
        parse_near(value)

    assert caught.value.code == "invalid_cell"
    assert caught.value.status_code == 422
    assert "27.45" not in caught.value.detail


def test_a_valid_bbox_is_parsed() -> None:
    assert parse_bbox("27.2,38.4,27.8,38.8") == BBox(27.2, 38.4, 27.8, 38.8)
    assert parse_bbox(" -180 , -85 , -0.5 , 85 ") == BBox(-180.0, -85.0, -0.5, 85.0)
    assert parse_bbox("-10,-10,169.99,10") == BBox(-10.0, -10.0, 169.99, 10.0)


@pytest.mark.parametrize(
    "value",
    [
        "27.2,38.4,27.8",
        "27.2,38.4,27.8,38.8,1",
        "a,38.4,27.8,38.8",
        "27.2,38.4,27.8,",
        "nan,38.4,27.8,38.8",
        "27.2,38.4,inf,38.8",
        "27.8,38.4,27.2,38.8",
        "27.2,38.8,27.8,38.4",
        "27.2,38.4,27.2,38.8",
        "-181,38.4,27.8,38.8",
        "27.2,38.4,180.5,38.8",
        "27.2,-85.1,27.8,38.8",
        "27.2,38.4,27.8,86",
        "-100,0,80,10",
        "-180,-85,180,85",
        "1" * 201,
    ],
)
def test_invalid_viewports_are_rejected(value: str) -> None:
    with pytest.raises(InvalidBBoxError) as caught:
        parse_bbox(value)

    assert caught.value.code == "invalid_bbox"
    assert caught.value.status_code == 422


def test_bbox_numbers_are_finite() -> None:
    bbox = parse_bbox("1e1,2E1,3e1,4e1")

    assert bbox == BBox(10.0, 20.0, 30.0, 40.0)
    assert all(math.isfinite(value) for value in (bbox.min_lon, bbox.max_lat))


def test_the_limiter_key_is_the_user_or_the_client_network() -> None:
    principal = Principal(
        user_id=uuid.uuid4(),
        role=UserRole.USER,
        token_version=0,
        jti=uuid.uuid4(),
        expires_at=datetime.now(UTC),
    )

    assert public_read_identifier(_request(), principal) == f"user:{principal.user_id}"
    assert public_read_identifier(_request(), None) == "10.1.2.3"
    assert public_read_identifier(_request(("2001:db8:1:2::5", 1)), None) == "2001:db8:1:2::/64"
