"""Phase 3 schema rules against the migrated database (rollback per test): the heatmap
contribution ledger, journal visibility, leaderboard tie-break and award revocation."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import h3
import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility
from app.modules.agenda.models import JournalEntry
from app.modules.badges.catalogue import DEFAULT_BADGES
from app.modules.badges.models import UserBadge
from app.modules.map.models import HeatmapContribution
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from tests.factories.auth import create_user
from tests.factories.badges import award_badge, create_badge
from tests.factories.observations import SPIL_LATITUDE, SPIL_LONGITUDE, create_observation
from tests.factories.species import create_species

pytestmark = pytest.mark.integration

OBSERVED_AT = datetime(2026, 4, 12, 9, 30, tzinfo=UTC)


def _cell(resolution: int) -> int:
    return int(h3.str_to_int(h3.latlng_to_cell(SPIL_LATITUDE, SPIL_LONGITUDE, resolution)))


@asynccontextmanager
async def violates(session: AsyncSession, constraint: str) -> AsyncIterator[None]:
    """Expect the block (flushed on exit) to violate ``constraint`` (in a SAVEPOINT)."""
    with pytest.raises(IntegrityError, match=f'"{constraint}"'):
        async with session.begin_nested():
            yield


async def _verified_observation(session: AsyncSession) -> Observation:
    user = await create_user(session, commit=False)
    species = await create_species(session, commit=False)
    return await create_observation(
        session,
        user_id=user.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        commit=False,
    )


def _contribution(observation: Observation, **values: object) -> sa.Insert:
    row: dict[str, object] = {
        "observation_id": observation.id,
        "species_id": observation.species_id,
        "category_code": "flower",
        "month": OBSERVED_AT.month,
        "cell_r4": _cell(4),
        "cell_r5": _cell(5),
        "cell_r6": _cell(6),
        "is_sensitive": True,
        "observed_at": OBSERVED_AT,
    }
    row.update(values)
    return sa.insert(HeatmapContribution).values(**row)


async def test_contributions_store_cells_at_their_resolutions(db_session: AsyncSession) -> None:
    observation = await _verified_observation(db_session)

    async with violates(db_session, "ck_heatmap_contributions_cell_r4_resolution"):
        await db_session.execute(_contribution(observation, cell_r4=_cell(5)))
    async with violates(db_session, "ck_heatmap_contributions_cell_r5_resolution"):
        await db_session.execute(_contribution(observation, cell_r5=_cell(6)))
    async with violates(db_session, "ck_heatmap_contributions_cell_r6_resolution"):
        await db_session.execute(_contribution(observation, cell_r6=_cell(7)))
    async with violates(db_session, "ck_heatmap_contributions_cells_nested"):
        await db_session.execute(_contribution(observation, cell_r5=None))
    async with violates(db_session, "ck_heatmap_contributions_month_range"):
        await db_session.execute(_contribution(observation, month=13))
    with pytest.raises(IntegrityError, match="cell_r4"):
        async with db_session.begin_nested():
            await db_session.execute(_contribution(observation, cell_r4=None))

    await db_session.execute(_contribution(observation, cell_r5=None, cell_r6=None))
    stored = await db_session.get(HeatmapContribution, observation.id)

    assert stored is not None
    assert (stored.cell_r4, stored.cell_r5, stored.cell_r6) == (_cell(4), None, None)
    assert stored.created_at is not None


async def test_one_contribution_per_observation_removed_with_it(db_session: AsyncSession) -> None:
    observation = await _verified_observation(db_session)
    await db_session.execute(_contribution(observation))

    async with violates(db_session, "pk_heatmap_contributions"):
        await db_session.execute(_contribution(observation))

    await db_session.execute(sa.delete(Observation).where(Observation.id == observation.id))
    remaining = await db_session.scalar(sa.select(sa.func.count()).select_from(HeatmapContribution))

    assert remaining == 0


async def test_journal_visibility_is_a_checked_enum(db_session: AsyncSession) -> None:
    observation = await _verified_observation(db_session)
    values = {
        "id": uuid.uuid4(),
        "user_id": observation.user_id,
        "observation_id": observation.id,
        "species_id": observation.species_id,
        "category_code": "flower",
        "observed_at": OBSERVED_AT,
    }

    async with violates(db_session, "ck_journal_entries_visibility"):
        await db_session.execute(
            sa.text(
                "INSERT INTO journal_entries (id, user_id, observation_id, species_id, "
                "category_code, observed_at, visibility) VALUES (:id, :user_id, "
                ":observation_id, :species_id, :category_code, :observed_at, 'everyone')"
            ),
            values,
        )
    with pytest.raises(IntegrityError, match="visibility"):
        async with db_session.begin_nested():
            await db_session.execute(sa.insert(JournalEntry).values(**values))

    await db_session.execute(
        sa.insert(JournalEntry).values(**values, visibility=ContentVisibility.FOLLOWERS)
    )
    stored = await db_session.scalar(
        sa.select(JournalEntry.visibility).where(JournalEntry.observation_id == observation.id)
    )
    assert stored is ContentVisibility.FOLLOWERS


async def test_a_revoker_needs_a_revocation_and_is_cleared_with_the_account(
    db_session: AsyncSession,
) -> None:
    user = await create_user(db_session, commit=False)
    moderator = await create_user(db_session, commit=False)
    badge = await create_badge(db_session, commit=False)

    async with violates(db_session, "ck_user_badges_revoker_has_revocation"):
        db_session.add(UserBadge(user_id=user.id, badge_id=badge.id, revoked_by_id=moderator.id))

    award = await award_badge(
        db_session, user_id=user.id, badge_id=badge.id, revoked_by_id=moderator.id, commit=False
    )
    # The revoked row keeps blocking a re-award of the same badge.
    async with violates(db_session, "uq_user_badges_user_id_badge_id_context_key"):
        await award_badge(db_session, user_id=user.id, badge_id=badge.id, commit=False)
    repeatable = await award_badge(
        db_session,
        user_id=user.id,
        badge_id=badge.id,
        context_key="contest-2",
        revoked=True,
        commit=False,
    )

    gone = {"id": moderator.id}
    await db_session.execute(sa.text("DELETE FROM user_profiles WHERE user_id = :id"), gone)
    await db_session.execute(sa.text("DELETE FROM users WHERE id = :id"), gone)
    row = (
        await db_session.execute(
            sa.select(UserBadge.revoked_at, UserBadge.revoked_by_id).where(UserBadge.id == award.id)
        )
    ).one()

    assert row.revoked_at is not None
    assert row.revoked_by_id is None
    assert repeatable.revoked_at is not None
    assert repeatable.revoked_by_id is None


async def test_the_default_catalogue_is_present_after_migrating(db_session: AsyncSession) -> None:
    codes = set(await db_session.scalars(sa.text("SELECT code FROM badges WHERE is_active")))

    assert {badge.code for badge in DEFAULT_BADGES} <= codes
