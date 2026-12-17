"""Test data and probes of the contests integration tests.

Observations are stored with :func:`tests.factories.agenda.create_verified_observation`
(public photo derivatives) at the Spil Dağı test point, ``hours`` after
:data:`~tests.factories.observations.DEFAULT_OBSERVED_AT`; contests default
to the window :data:`WINDOW_START` .. :data:`WINDOW_END` around it.
:func:`standing` and :func:`entries_of` read the committed state.
"""

# Turkish names and places: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF002, RUF003

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

import h3
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility, LocationVisibility
from app.events.models import OutboxEvent
from app.modules.contests.enums import ContestScoring, ContestStatus, EntryStatus
from app.modules.contests.models import Contest, ContestEntry, ContestParticipant
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from tests.factories.agenda import create_verified_observation
from tests.factories.contests import add_participant, create_contest
from tests.factories.events import deleted_event, envelope, revoked_event, verified_event
from tests.factories.observations import DEFAULT_OBSERVED_AT, SPIL_LATITUDE, SPIL_LONGITUDE

WINDOW_START: Final = DEFAULT_OBSERVED_AT - timedelta(days=10)
WINDOW_END: Final = DEFAULT_OBSERVED_AT + timedelta(days=10)
# Spil Dağı and the Manisa plain (lon 27.20..27.80, lat 38.45..38.80).
MANISA_REGION_WKT: Final = (
    "MULTIPOLYGON(((27.20 38.45, 27.80 38.45, 27.80 38.80, 27.20 38.80, 27.20 38.45)))"
)
# Far from the test point (Istanbul area).
ISTANBUL_REGION_WKT: Final = (
    "MULTIPOLYGON(((28.80 40.90, 29.20 40.90, 29.20 41.20, 28.80 41.20, 28.80 40.90)))"
)


async def contest(
    session: AsyncSession,
    *,
    status: ContestStatus = ContestStatus.ACTIVE,
    scoring_rule: ContestScoring = ContestScoring.UNIQUE_SPECIES,
    starts_at: datetime = WINDOW_START,
    ends_at: datetime = WINDOW_END,
    **values: Any,
) -> Contest:
    """A contest over the default window."""
    return await create_contest(
        session,
        status=status,
        scoring_rule=scoring_rule,
        starts_at=starts_at,
        ends_at=ends_at,
        **values,
    )


async def joined(session: AsyncSession, contest_id: uuid.UUID, user_id: uuid.UUID) -> None:
    await add_participant(session, contest_id=contest_id, user_id=user_id)


async def observe(
    session: AsyncSession,
    user_id: uuid.UUID,
    species_id: uuid.UUID,
    *,
    hours: float = 0,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    requested: LocationVisibility = LocationVisibility.EXACT,
    sensitive: bool = False,
    status: ObservationStatus = ObservationStatus.VERIFIED,
    latitude: float = SPIL_LATITUDE,
    longitude: float = SPIL_LONGITUDE,
    deleted: bool = False,
) -> Observation:
    """A stored observation (verified by default) with public photo derivatives."""
    return await create_verified_observation(
        session,
        user_id=user_id,
        species_id=species_id,
        observed_at=DEFAULT_OBSERVED_AT + timedelta(hours=hours),
        visibility=visibility,
        status=status,
        requested=requested,
        is_location_sensitive=sensitive,
        latitude=latitude,
        longitude=longitude,
        deleted=deleted,
    )


def verified(observation: Observation) -> dict[str, Any]:
    return envelope(verified_event(observation))


def deleted(observation: Observation) -> dict[str, Any]:
    return envelope(deleted_event(observation))


def revoked(observation: Observation) -> dict[str, Any]:
    return envelope(revoked_event(observation))


@dataclass(frozen=True, slots=True)
class StandingRow:
    score: float
    entry_count: int
    last_scored_at: datetime | None
    final_rank: int | None
    is_winner: bool


async def standing(
    session: AsyncSession, contest_id: uuid.UUID, user_id: uuid.UUID
) -> StandingRow | None:
    """The committed participation row."""
    await session.commit()
    row = (
        await session.execute(
            sa.select(
                ContestParticipant.score,
                ContestParticipant.entry_count,
                ContestParticipant.last_scored_at,
                ContestParticipant.final_rank,
                ContestParticipant.is_winner,
            ).where(
                ContestParticipant.contest_id == contest_id, ContestParticipant.user_id == user_id
            )
        )
    ).first()
    await session.commit()
    if row is None:
        return None
    return StandingRow(
        float(row.score), int(row.entry_count), row.last_scored_at, row.final_rank, row.is_winner
    )


@dataclass(frozen=True, slots=True)
class EntryRow:
    observation_id: uuid.UUID
    status: EntryStatus
    points: float
    created_at: datetime


async def entries_of(
    session: AsyncSession, contest_id: uuid.UUID, user_id: uuid.UUID | None = None
) -> dict[uuid.UUID, EntryRow]:
    """The committed entries of a contest (of one user), by observation id."""
    await session.commit()
    query = sa.select(
        ContestEntry.observation_id,
        ContestEntry.status,
        ContestEntry.points,
        ContestEntry.created_at,
    ).where(ContestEntry.contest_id == contest_id)
    if user_id is not None:
        query = query.where(ContestEntry.user_id == user_id)
    rows = (await session.execute(query)).all()
    await session.commit()
    return {
        row.observation_id: EntryRow(
            row.observation_id, EntryStatus(row.status), float(row.points), row.created_at
        )
        for row in rows
    }


async def finalized_events(session: AsyncSession) -> list[dict[str, Any]]:
    """Payloads of the recorded ``contest.finalized`` events, oldest first."""
    await session.commit()
    rows = await session.scalars(
        sa.select(OutboxEvent.payload)
        .where(OutboxEvent.event_type == "contest.finalized")
        .order_by(OutboxEvent.id)
    )
    payloads = [dict(payload) for payload in rows]
    await session.commit()
    return payloads


async def soft_delete(session: AsyncSession, observation: Observation) -> None:
    """Mark an observation deleted (as the owner's DELETE does)."""
    await session.execute(
        sa.update(Observation)
        .where(Observation.id == observation.id)
        .values(deleted_at=sa.func.now())
    )
    await session.commit()


def cell_centre_of(latitude: float, longitude: float, resolution: int) -> tuple[float, float]:
    """``(latitude, longitude)`` of the centre of the H3 cell containing the point."""
    lat, lng = h3.cell_to_latlng(h3.latlng_to_cell(latitude, longitude, resolution))
    return float(lat), float(lng)


def box_wkt(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> str:
    """A rectangle as a MULTIPOLYGON WKT."""
    return (
        f"MULTIPOLYGON((({min_lon} {min_lat}, {max_lon} {min_lat}, {max_lon} {max_lat}, "
        f"{min_lon} {max_lat}, {min_lon} {min_lat})))"
    )
