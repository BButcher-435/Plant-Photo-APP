"""Request bodies of the contests API: slugs, required fields, nulls."""

# Turkish names and places: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from app.modules.contests.schemas import (
    AnnouncementUpdateIn,
    ContestCreateIn,
    ContestUpdateIn,
    EventUpdateIn,
    MeetingPointIn,
)

BASE: dict[str, Any] = {
    "title": "Manisa Endemik Flora Haftası",
    "scoring_rule": "unique_species",
    "starts_at": datetime(2027, 3, 1, tzinfo=UTC).isoformat(),
    "ends_at": datetime(2027, 3, 8, tzinfo=UTC).isoformat(),
}


@pytest.mark.parametrize("slug", ["abc", "manisa-flora-2027", "a1-b2-c3", "x" * 120])
def test_valid_slugs(slug: str) -> None:
    assert ContestCreateIn.model_validate({**BASE, "slug": slug}).slug == slug


@pytest.mark.parametrize(
    "slug",
    ["ab", "x" * 121, "Manisa", "manisa--flora", "-manisa", "manisa-", "manisa_flora", "çiçek"],
)
def test_invalid_slugs(slug: str) -> None:
    with pytest.raises(ValidationError):
        ContestCreateIn.model_validate({**BASE, "slug": slug})


def test_unknown_fields_are_refused() -> None:
    with pytest.raises(ValidationError):
        ContestCreateIn.model_validate({**BASE, "slug": "abc", "status": "active"})


def test_timestamps_must_carry_an_offset() -> None:
    with pytest.raises(ValidationError):
        ContestCreateIn.model_validate({**BASE, "slug": "abc", "starts_at": "2027-03-01T00:00:00"})


@pytest.mark.parametrize("limit", [0, 100_001])
def test_the_entry_limit_is_bounded(limit: int) -> None:
    with pytest.raises(ValidationError):
        ContestCreateIn.model_validate({**BASE, "slug": "abc", "max_entries_per_user": limit})


@pytest.mark.parametrize("field", ["title", "scoring_rule", "starts_at", "ends_at", "categories"])
def test_contest_updates_refuse_null_for_required_fields(field: str) -> None:
    with pytest.raises(ValidationError, match=f"{field} cannot be null"):
        ContestUpdateIn.model_validate({field: None})


@pytest.mark.parametrize(
    "field", ["description", "region", "max_entries_per_user", "prize_badge_id"]
)
def test_contest_updates_may_clear_optional_fields(field: str) -> None:
    update = ContestUpdateIn.model_validate({field: None})

    assert update.model_fields_set == {field}


def test_other_updates_refuse_null_for_required_fields() -> None:
    with pytest.raises(ValidationError):
        AnnouncementUpdateIn.model_validate({"title": None})
    with pytest.raises(ValidationError):
        EventUpdateIn.model_validate({"starts_at": None})
    assert AnnouncementUpdateIn.model_validate({"expires_at": None}).model_fields_set == {
        "expires_at"
    }


@pytest.mark.parametrize(
    "point",
    [
        {"latitude": 91, "longitude": 0},
        {"latitude": 0, "longitude": -181},
        {"latitude": "nan", "longitude": 0},
    ],
)
def test_meeting_points_are_wgs84(point: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        MeetingPointIn.model_validate(point)
