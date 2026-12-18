"""The seed's clock: anchors, anchor-relative dates and the states contests move through."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.seed import data
from app.seed.clock import anchor_of, implied_contest_state, resolve

ANCHOR = datetime(2027, 3, 1, 9, 30, tzinfo=UTC)
GRACE_HOURS = 48
STEP = timedelta(hours=6)
DAY = timedelta(days=1)


# The states of every anchor-relative contest after the anchor, worked out by hand
# from its dates and the 48 h finalisation grace: (until offset, state), then the last.
TIMELINES: dict[str, tuple[tuple[tuple[timedelta, str], ...], str]] = {
    # anchor-8d .. anchor-1d
    "agac-dostlari-haftasi": (((1 * DAY, "finished"),), "finalized"),
    # anchor-3d .. anchor+11d
    "kayac-ve-mineral-avi": (((11 * DAY, "active"), (13 * DAY, "finished")), "finalized"),
    # anchor+7d .. anchor+14d
    "kus-gocu-gozlem-haftasi": (
        ((7 * DAY, "scheduled"), (14 * DAY, "active"), (16 * DAY, "finished")),
        "finalized",
    ),
    # a draft dated anchor+30d .. anchor+40d (its dates alone imply "scheduled")
    "karadeniz-orkideleri-sayimi": ((), "scheduled"),
}


def _expected(slug: str, offset: timedelta) -> str:
    steps, last = TIMELINES[slug]
    return next((state for until, state in steps if offset < until), last)


def test_anchor_relative_contests_move_through_their_states() -> None:
    relative = [contest for contest in data.CONTESTS if not contest.is_historical]
    assert {contest.slug for contest in relative} == set(TIMELINES)
    offset = timedelta(0)
    while offset <= 20 * DAY:
        for contest in relative:
            state = implied_contest_state(
                resolve(contest.starts, anchor=ANCHOR),
                resolve(contest.ends, anchor=ANCHOR),
                now=ANCHOR + offset,
                grace_hours=GRACE_HOURS,
            )
            assert state == _expected(contest.slug, offset), (contest.slug, offset)
        offset += STEP


def test_states_change_exactly_at_the_boundaries() -> None:
    starts = datetime(2027, 5, 1, tzinfo=UTC)
    ends = starts + 7 * DAY
    grace = timedelta(hours=GRACE_HOURS)
    second = timedelta(seconds=1)
    for now, state in (
        (starts - second, "scheduled"),
        (starts, "active"),
        (ends - second, "active"),
        (ends, "finished"),
        (ends + grace - second, "finished"),
        (ends + grace, "finalized"),
    ):
        assert implied_contest_state(starts, ends, now=now, grace_hours=GRACE_HOURS) == state
    with pytest.raises(ValueError, match="end after"):
        implied_contest_state(ends, starts, now=starts, grace_hours=GRACE_HOURS)


def test_anchor_is_the_utc_minute() -> None:
    local = datetime(2027, 3, 1, 12, 30, 59, 999, tzinfo=timezone(timedelta(hours=3)))
    assert anchor_of(local) == ANCHOR
    with pytest.raises(ValueError, match="aware"):
        anchor_of(datetime(2027, 3, 1, 9, 30))  # noqa: DTZ001


def test_resolve_keeps_absolute_dates_and_offsets_relative_ones() -> None:
    absolute = datetime(2025, 4, 20, 11, 5, tzinfo=data.TURKEY_TIME)
    assert resolve(absolute, anchor=ANCHOR) is absolute
    assert resolve(timedelta(days=-6, hours=2), anchor=ANCHOR) == ANCHOR - 6 * DAY + timedelta(
        hours=2
    )
