"""Contest scoring and ranking: pure functions, no I/O.

Scoring (one participant, recomputed whole on every change)
-----------------------------------------------------------
A participant's entries are ordered by ``(observed_at, observation_id)``.
The first ``max_entries_per_user`` of them are ``counted`` (``None``: no
limit), later ones ``disqualified`` with 0 points. Points of a counted entry
depend on the contest's scoring rule (:class:`ContestScoring`):

* ``unique_species``: 1 for the first counted entry of each species, else 0;
* ``endemic_count``: the same, restricted to endemic species (entries of
  non-endemic species earn 0);
* ``verified_count``: 1 per counted entry;
* ``rarity_weighted``: ``1 + 2 * rarity`` (``species.rarity_of``, in
  [0, 1]) for the first counted entry of each species, else 0.

``score`` is the sum of the points, ``entry_count`` the number of counted
entries and ``last_scored_at`` the latest ``created_at`` of an entry that
earned points (``None`` without points): of two equal scores, whoever
reached it first ranks higher. Recomputing from the whole entry set makes
the result exact and independent of the order in which entries arrived.

Ranking
-------
Participants are ordered by ``score`` descending, ``last_scored_at``
ascending (no points last) and ``user_id`` (:func:`standing_key`), the
order of the ``ix_contest_participants_leaderboard`` index. Ranks are the
1-based positions in that order (never shared), and the first
``winners_count`` participants with a positive score are the winners.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from app.modules.contests.enums import ContestScoring, EntryStatus

# Points of a rarity-weighted first sighting: BASE + RARITY_FACTOR * rarity.
RARITY_BASE_POINTS: Final = 1.0
RARITY_FACTOR: Final = 2.0
ONE_POINT: Final = 1.0
NO_POINTS: Final = 0.0
# Stands in for a missing ``last_scored_at`` in sort keys (sorted last anyway).
_NEVER: Final = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class EntryFacts:
    """What scoring needs to know about one entry (and its observation's species)."""

    entry_id: uuid.UUID
    observation_id: uuid.UUID
    species_id: uuid.UUID
    observed_at: datetime
    created_at: datetime
    is_endemic: bool
    # species.rarity_of(...) of the entry's species, in [0, 1].
    rarity: float


@dataclass(frozen=True, slots=True)
class ScoredEntry:
    """An entry's status and points after scoring."""

    entry_id: uuid.UUID
    status: EntryStatus
    points: float


@dataclass(frozen=True, slots=True)
class ParticipantScore:
    """A participant's standing and the scored entries it was computed from."""

    score: float
    entry_count: int
    last_scored_at: datetime | None
    entries: tuple[ScoredEntry, ...]


# Points of a counted entry: (entry, first counted entry of its species?) -> points.
PointsRule = Callable[[EntryFacts, bool], float]


def _unique_species(entry: EntryFacts, first_of_species: bool) -> float:
    return ONE_POINT if first_of_species else NO_POINTS


def _endemic_count(entry: EntryFacts, first_of_species: bool) -> float:
    return ONE_POINT if first_of_species and entry.is_endemic else NO_POINTS


def _verified_count(entry: EntryFacts, first_of_species: bool) -> float:
    return ONE_POINT


def _clamped_rarity(value: float) -> float:
    return min(1.0, max(0.0, value)) if math.isfinite(value) else 0.0


def _rarity_weighted(entry: EntryFacts, first_of_species: bool) -> float:
    if not first_of_species:
        return NO_POINTS
    return RARITY_BASE_POINTS + RARITY_FACTOR * _clamped_rarity(entry.rarity)


POINTS_RULES: Final[Mapping[ContestScoring, PointsRule]] = {
    ContestScoring.UNIQUE_SPECIES: _unique_species,
    ContestScoring.ENDEMIC_COUNT: _endemic_count,
    ContestScoring.VERIFIED_COUNT: _verified_count,
    ContestScoring.RARITY_WEIGHTED: _rarity_weighted,
}


def entry_order_key(entry: EntryFacts) -> tuple[datetime, uuid.UUID]:
    """The order in which entries count: ``(observed_at, observation_id)``."""
    return entry.observed_at, entry.observation_id


def score_participant(
    rule: ContestScoring, entries: Iterable[EntryFacts], *, max_entries_per_user: int | None
) -> ParticipantScore:
    """Score one participant's entries (see the module docstring).

    ``max_entries_per_user`` ``None`` means unlimited; otherwise it must be
    positive (:class:`ValueError`).
    """
    if max_entries_per_user is not None and max_entries_per_user < 1:
        msg = "max_entries_per_user must be positive or None"
        raise ValueError(msg)
    points_of = POINTS_RULES[ContestScoring(rule)]
    ordered = sorted(entries, key=entry_order_key)
    seen_species: set[uuid.UUID] = set()
    scored: list[ScoredEntry] = []
    total = 0.0
    counted = 0
    last_scored_at: datetime | None = None
    for entry in ordered:
        if max_entries_per_user is not None and counted >= max_entries_per_user:
            scored.append(ScoredEntry(entry.entry_id, EntryStatus.DISQUALIFIED, NO_POINTS))
            continue
        counted += 1
        first_of_species = entry.species_id not in seen_species
        seen_species.add(entry.species_id)
        points = points_of(entry, first_of_species)
        if points > 0:
            total += points
            if last_scored_at is None or entry.created_at > last_scored_at:
                last_scored_at = entry.created_at
        scored.append(ScoredEntry(entry.entry_id, EntryStatus.COUNTED, points))
    return ParticipantScore(
        score=total, entry_count=counted, last_scored_at=last_scored_at, entries=tuple(scored)
    )


@dataclass(frozen=True, slots=True)
class Standing:
    """A participant's current standing (what ranking needs)."""

    user_id: uuid.UUID
    score: float
    last_scored_at: datetime | None


@dataclass(frozen=True, slots=True)
class RankedStanding:
    """A participant's final position."""

    user_id: uuid.UUID
    rank: int
    score: float
    is_winner: bool


def standing_key(standing: Standing) -> tuple[float, bool, datetime, uuid.UUID]:
    """Sort key of the ranking: score DESC, last_scored_at ASC NULLS LAST, user_id.

    The same order as ``ix_contest_participants_leaderboard`` (Python orders
    UUIDs by their 128-bit value, PostgreSQL by their bytes: the same order).
    """
    reached = standing.last_scored_at
    return (-standing.score, reached is None, reached or _NEVER, standing.user_id)


def rank_standings(standings: Iterable[Standing], *, winners_count: int) -> list[RankedStanding]:
    """Every participant's rank (1-based position in :func:`standing_key` order)
    and whether they won (among the first ``winners_count``, with a positive score)."""
    if winners_count < 1:
        msg = "winners_count must be positive"
        raise ValueError(msg)
    ordered: Sequence[Standing] = sorted(standings, key=standing_key)
    return [
        RankedStanding(
            user_id=standing.user_id,
            rank=position,
            score=standing.score,
            is_winner=position <= winners_count and standing.score > 0,
        )
        for position, standing in enumerate(ordered, start=1)
    ]
