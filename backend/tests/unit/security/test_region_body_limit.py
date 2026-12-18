"""The request body limit and the contest region vertex limit agree.

A region the vertex limit admits must reach the region rules (201 or 422
``invalid_region``), not the body limit (413 ``payload_too_large``): the
settings refuse a vertex limit whose regions would not fit in a body.
"""

from __future__ import annotations

import json
import random
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import (
    CONTEST_BODY_ALLOWANCE_BYTES,
    REGION_POSITION_JSON_BYTES,
    Settings,
)

MIB = 1024 * 1024


def _settings(**values: Any) -> Settings:
    # Never read a developer's .env file from inside the test-suite.
    return Settings(_env_file=None, **values)


def _largest_vertex_count(body_limit: int) -> int:
    return (body_limit - CONTEST_BODY_ALLOWANCE_BYTES) // REGION_POSITION_JSON_BYTES


def test_the_defaults_fit() -> None:
    settings = _settings()

    assert settings.contests.region_max_vertices <= _largest_vertex_count(
        settings.http.max_request_body_bytes
    )


def test_a_vertex_limit_beyond_the_body_limit_is_refused() -> None:
    with pytest.raises(ValidationError, match=r"region_max_vertices.*max_request_body_bytes"):
        _settings(contests={"region_max_vertices": 100_000})

    largest = _largest_vertex_count(MIB)
    assert _settings(contests={"region_max_vertices": largest}).contests.region_max_vertices
    with pytest.raises(ValidationError, match="region_max_vertices"):
        _settings(contests={"region_max_vertices": largest + 1})


def test_a_raised_or_disabled_body_limit_admits_a_larger_vertex_limit() -> None:
    raised = _settings(
        contests={"region_max_vertices": 100_000}, http={"max_request_body_bytes": 8 * MIB}
    )
    disabled = _settings(
        contests={"region_max_vertices": 100_000}, http={"max_request_body_bytes": 0}
    )

    assert raised.contests.region_max_vertices == 100_000
    assert disabled.contests.region_max_vertices == 100_000


def test_the_largest_admitted_region_fits_in_the_body() -> None:
    """The longest contest body the limits admit, sent as compact JSON, fits."""
    limit = MIB
    vertices = _largest_vertex_count(limit)
    rng = random.Random(5)
    # Full double precision: 17 significant digits, a sign, three or two integer digits.
    ring = [
        [-100.0 - rng.random() * 79.9, -10.0 - rng.random() * 79.9] for _ in range(vertices - 1)
    ]
    ring.append(ring[0])
    longest_text = "\U0001f33f" * 20_000  # four UTF-8 bytes a character
    body = {
        "slug": "s" * 120,
        "title": "\U0001f33f" * 200,
        "description": longest_text,
        "rules_text": longest_text,
        "scoring_rule": "unique_species",
        "starts_at": "2026-05-01T00:00:00+00:00",
        "ends_at": "2026-06-01T00:00:00+00:00",
        "categories": ["plant", "insect", "bird", "mammal", "fungus"],
        "region_name": "\U0001f33f" * 120,
        "region": {"type": "Polygon", "coordinates": [ring]},
        "endemic_only": False,
        "max_entries_per_user": 1000,
        "prize_badge_id": "01938d7a-0000-7000-8000-000000000000",
        "cover_observation_id": "01938d7a-0000-7000-8000-000000000001",
    }
    encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    position_bytes = [len(json.dumps(position, separators=(",", ":"))) + 1 for position in ring]

    # The positions really are full precision (about 41 bytes each with the comma).
    assert sum(position_bytes) / len(position_bytes) > 40
    assert max(position_bytes) <= REGION_POSITION_JSON_BYTES
    assert len(encoded) <= limit
