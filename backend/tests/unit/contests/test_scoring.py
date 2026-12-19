"""Contest scoring and ranking: every rule, the entry limit and the tie-breaks."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.modules.contests.enums import ContestScoring, EntryStatus
from app.modules.contests.scoring import (
    EntryFacts,
    ParticipantScore,
    RankedStanding,
    ScoredEntry,
    Standing,
    rank_standings,
    score_participant,
    standing_key,
)

T0 = datetime(2026, 4, 1, 8, 0, tzinfo=UTC)
ANEMONE = uuid.UUID("00000000-0000-7000-8000-00000000000a")
TULIP = uuid.UUID("00000000-0000-7000-8000-00000000000b")
OAK = uuid.UUID("00000000-0000-7000-8000-00000000000c")


def _entry(
    number: int,
    species: uuid.UUID,
    *,
    observed_hours: float,
    created_minutes: float | None = None,
    endemic: bool = False,
    rarity: float = 0.0,
) -> EntryFacts:
    return EntryFacts(
        entry_id=uuid.UUID(int=1000 + number),
        observation_id=uuid.UUID(int=number),
        species_id=species,
        observed_at=T0 + timedelta(hours=observed_hours),
        created_at=T0
        + timedelta(minutes=created_minutes if created_minutes is not None else number),
        is_endemic=endemic,
        rarity=rarity,
    )


def _by_entry(result: ParticipantScore) -> dict[int, tuple[EntryStatus, float]]:
    return {entry.entry_id.int - 1000: (entry.status, entry.points) for entry in result.entries}


# Three entries arriving out of order: the scheduled order is by observed_at.
ENTRIES = [
    _entry(3, ANEMONE, observed_hours=5, created_minutes=30, endemic=True, rarity=0.8),
    _entry(1, ANEMONE, observed_hours=1, created_minutes=10, endemic=True, rarity=0.8),
    _entry(2, TULIP, observed_hours=3, created_minutes=20, rarity=0.25),
    _entry(4, OAK, observed_hours=7, created_minutes=40, rarity=0.0),
]


def test_unique_species_scores_the_first_counted_entry_of_each_species() -> None:
    result = score_participant(ContestScoring.UNIQUE_SPECIES, ENTRIES, max_entries_per_user=None)

    assert _by_entry(result) == {
        1: (EntryStatus.COUNTED, 1.0),
        2: (EntryStatus.COUNTED, 1.0),
        3: (EntryStatus.COUNTED, 0.0),
        4: (EntryStatus.COUNTED, 1.0),
    }
    assert result.score == 3.0
    assert result.entry_count == 4
    assert result.last_scored_at == T0 + timedelta(minutes=40)


def test_endemic_count_only_scores_endemic_species() -> None:
    result = score_participant(ContestScoring.ENDEMIC_COUNT, ENTRIES, max_entries_per_user=None)

    assert _by_entry(result) == {
        1: (EntryStatus.COUNTED, 1.0),
        2: (EntryStatus.COUNTED, 0.0),
        3: (EntryStatus.COUNTED, 0.0),
        4: (EntryStatus.COUNTED, 0.0),
    }
    assert result.score == 1.0
    assert result.entry_count == 4
    # Only the endemic first sighting earned points.
    assert result.last_scored_at == T0 + timedelta(minutes=10)


def test_verified_count_scores_every_counted_entry() -> None:
    result = score_participant(ContestScoring.VERIFIED_COUNT, ENTRIES, max_entries_per_user=None)

    assert {points for _, points in _by_entry(result).values()} == {1.0}
    assert result.score == 4.0
    assert result.entry_count == 4
    assert result.last_scored_at == T0 + timedelta(minutes=40)


def test_rarity_weighted_scores_one_plus_twice_the_rarity_per_new_species() -> None:
    result = score_participant(ContestScoring.RARITY_WEIGHTED, ENTRIES, max_entries_per_user=None)

    assert _by_entry(result) == {
        1: (EntryStatus.COUNTED, pytest.approx(2.6)),
        2: (EntryStatus.COUNTED, pytest.approx(1.5)),
        3: (EntryStatus.COUNTED, 0.0),
        4: (EntryStatus.COUNTED, 1.0),
    }
    assert result.score == pytest.approx(5.1)


@pytest.mark.parametrize("rarity", [math.nan, math.inf, -0.5, 1.7])
def test_rarity_outside_the_unit_interval_is_clamped(rarity: float) -> None:
    entry = _entry(1, ANEMONE, observed_hours=1, rarity=rarity)

    result = score_participant(ContestScoring.RARITY_WEIGHTED, [entry], max_entries_per_user=None)

    expected = 3.0 if rarity == 1.7 else 1.0
    assert result.score == pytest.approx(expected)


@pytest.mark.parametrize(
    ("rule", "score", "last_minute"),
    [
        (ContestScoring.UNIQUE_SPECIES, 2.0, 20),
        (ContestScoring.VERIFIED_COUNT, 2.0, 20),
        (ContestScoring.ENDEMIC_COUNT, 1.0, 10),
        (ContestScoring.RARITY_WEIGHTED, 4.1, 20),
    ],
)
def test_entries_beyond_the_limit_are_disqualified_in_observation_order(
    rule: ContestScoring, score: float, last_minute: int
) -> None:
    result = score_participant(rule, ENTRIES, max_entries_per_user=2)

    statuses = {number: status for number, (status, _) in _by_entry(result).items()}
    assert statuses == {
        1: EntryStatus.COUNTED,
        2: EntryStatus.COUNTED,
        3: EntryStatus.DISQUALIFIED,
        4: EntryStatus.DISQUALIFIED,
    }
    assert all(points == 0.0 for number, (_, points) in _by_entry(result).items() if number > 2)
    assert result.entry_count == 2
    assert result.score == pytest.approx(score)
    assert result.last_scored_at == T0 + timedelta(minutes=last_minute)


def test_no_limit_counts_everything() -> None:
    many = [_entry(n, uuid.UUID(int=n), observed_hours=n) for n in range(1, 60)]

    result = score_participant(ContestScoring.VERIFIED_COUNT, many, max_entries_per_user=None)

    assert result.entry_count == 59
    assert {entry.status for entry in result.entries} == {EntryStatus.COUNTED}


def test_a_disqualified_first_sighting_frees_the_species_for_no_later_entry() -> None:
    # The limit keeps the two earliest entries; the later anemone stays disqualified
    # even though it would be a new species among the counted entries.
    entries = [
        _entry(1, TULIP, observed_hours=1),
        _entry(2, OAK, observed_hours=2),
        _entry(3, ANEMONE, observed_hours=3),
    ]

    result = score_participant(ContestScoring.UNIQUE_SPECIES, entries, max_entries_per_user=2)

    assert _by_entry(result)[3] == (EntryStatus.DISQUALIFIED, 0.0)
    assert result.score == 2.0


def test_equal_observation_times_are_ordered_by_observation_id() -> None:
    entries = [
        _entry(9, ANEMONE, observed_hours=1),
        _entry(5, ANEMONE, observed_hours=1),
    ]

    result = score_participant(ContestScoring.UNIQUE_SPECIES, entries, max_entries_per_user=1)

    assert _by_entry(result) == {
        5: (EntryStatus.COUNTED, 1.0),
        9: (EntryStatus.DISQUALIFIED, 0.0),
    }


def test_the_result_does_not_depend_on_the_arrival_order() -> None:
    forward = score_participant(ContestScoring.RARITY_WEIGHTED, ENTRIES, max_entries_per_user=3)
    backward = score_participant(
        ContestScoring.RARITY_WEIGHTED, list(reversed(ENTRIES)), max_entries_per_user=3
    )

    assert forward == backward


def test_no_entries_score_nothing() -> None:
    assert score_participant(
        ContestScoring.UNIQUE_SPECIES, [], max_entries_per_user=None
    ) == ParticipantScore(score=0.0, entry_count=0, last_scored_at=None, entries=())


def test_entries_without_points_leave_last_scored_at_empty() -> None:
    result = score_participant(
        ContestScoring.ENDEMIC_COUNT,
        [_entry(1, TULIP, observed_hours=1)],
        max_entries_per_user=None,
    )

    assert result.entries == (ScoredEntry(uuid.UUID(int=1001), EntryStatus.COUNTED, 0.0),)
    assert result.score == 0.0
    assert result.entry_count == 1
    assert result.last_scored_at is None


def test_last_scored_at_is_the_latest_creation_among_scoring_entries() -> None:
    # The latest observation was entered first (e.g. a backfill ran before a late event).
    entries = [
        _entry(1, ANEMONE, observed_hours=1, created_minutes=50),
        _entry(2, TULIP, observed_hours=2, created_minutes=5),
    ]

    result = score_participant(ContestScoring.UNIQUE_SPECIES, entries, max_entries_per_user=None)

    assert result.last_scored_at == T0 + timedelta(minutes=50)


@pytest.mark.parametrize("limit", [0, -1])
def test_the_entry_limit_must_be_positive(limit: int) -> None:
    with pytest.raises(ValueError, match="max_entries_per_user"):
        score_participant(ContestScoring.UNIQUE_SPECIES, ENTRIES, max_entries_per_user=limit)


# --- Ranking ----------------------------------------------------------------------------------


def _standing(user: int, score: float, reached_minutes: float | None) -> Standing:
    return Standing(
        user_id=uuid.UUID(int=user),
        score=score,
        last_scored_at=T0 + timedelta(minutes=reached_minutes)
        if reached_minutes is not None
        else None,
    )


def test_ranking_orders_by_score_then_first_to_reach_it_then_user_id() -> None:
    standings = [
        _standing(7, 3.0, 30),
        _standing(2, 5.0, 50),
        _standing(9, 3.0, 10),
        _standing(4, 3.0, 10),
        _standing(1, 3.0, None),
        _standing(8, 0.0, None),
        _standing(3, 0.0, None),
    ]

    ranked = rank_standings(standings, winners_count=3)

    assert [(item.user_id.int, item.rank) for item in ranked] == [
        (2, 1),
        (4, 2),
        (9, 3),
        (7, 4),
        (1, 5),
        (3, 6),
        (8, 7),
    ]
    assert [item.user_id.int for item in ranked if item.is_winner] == [2, 4, 9]


def test_a_score_reached_one_microsecond_earlier_ranks_higher() -> None:
    early = Standing(uuid.UUID(int=9), 2.0, T0)
    late = Standing(uuid.UUID(int=1), 2.0, T0 + timedelta(microseconds=1))

    ranked = rank_standings([late, early], winners_count=1)

    assert [item.user_id for item in ranked] == [early.user_id, late.user_id]


def test_participants_without_points_never_win() -> None:
    ranked = rank_standings(
        [_standing(1, 1.0, 5), _standing(2, 0.0, None), _standing(3, 0.0, None)], winners_count=3
    )

    assert ranked == [
        RankedStanding(uuid.UUID(int=1), 1, 1.0, True),
        RankedStanding(uuid.UUID(int=2), 2, 0.0, False),
        RankedStanding(uuid.UUID(int=3), 3, 0.0, False),
    ]


def test_ranking_nobody_is_empty() -> None:
    assert rank_standings([], winners_count=3) == []


def test_the_winner_count_must_be_positive() -> None:
    with pytest.raises(ValueError, match="winners_count"):
        rank_standings([_standing(1, 1.0, 1)], winners_count=0)


def test_python_uuid_order_matches_the_database_byte_order() -> None:
    low = uuid.UUID("01000000-0000-7000-8000-000000000000")
    high = uuid.UUID("ff000000-0000-7000-8000-000000000000")

    assert standing_key(Standing(low, 1.0, T0)) < standing_key(Standing(high, 1.0, T0))
    assert low.bytes < high.bytes
