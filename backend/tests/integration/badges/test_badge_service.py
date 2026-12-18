"""The badges service: the interface other modules use (briefs, existence) and the
discovery statistics the rule engine evaluates."""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.core.storage import object_storage
from app.modules.auth.models import User
from app.modules.badges import service
from app.modules.badges.enums import BadgeTier
from app.modules.badges.models import Badge
from app.modules.observations.enums import ObservationStatus
from tests.factories.badges import create_badge, default_badge_id
from tests.factories.observations import create_observation
from tests.factories.species import create_species
from tests.integration.badges.helpers import verified_observation


async def test_badge_briefs_cover_active_and_retired_badges(
    session: AsyncSession, worker_resources: Settings
) -> None:
    retired = await create_badge(
        session, code="retired_prize", tier=BadgeTier.SPECIAL, is_active=False
    )
    await session.execute(
        sa.update(Badge).where(Badge.id == retired.id).values(icon_key="badges/retired.svg")
    )
    await session.commit()
    first = default_badge_id("first_discovery")

    briefs = await service.get_badge_briefs(session, [first, retired.id, uuid.uuid4()])

    assert set(briefs) == {first, retired.id}
    assert briefs[first] == service.BadgeBrief(
        id=first,
        code="first_discovery",
        name_tr="İlk Keşif",
        name_en="First Discovery",
        tier=BadgeTier.BRONZE,
        icon_url=None,
        is_active=True,
    )
    assert briefs[retired.id].is_active is False
    assert briefs[retired.id].tier is BadgeTier.SPECIAL
    assert briefs[retired.id].icon_url == object_storage.public_url("badges/retired.svg")
    assert await service.get_badge_briefs(session, []) == {}


async def test_badge_exists(session: AsyncSession) -> None:
    retired = await create_badge(session, is_active=False)

    assert await service.badge_exists(session, default_badge_id("contest_champion")) is True
    assert await service.badge_exists(session, retired.id) is True
    assert await service.badge_exists(session, uuid.uuid4()) is False


async def test_discovery_statistics_count_verified_live_species(
    session: AsyncSession, observer: User
) -> None:
    flower = await create_species(session, category_code="flower", is_endemic=True)
    tree = await create_species(session, category_code="tree")
    retired = await create_species(session, category_code="rock", is_active=False)
    deleted_only = await create_species(session, category_code="insect")
    await verified_observation(session, observer.id, flower.id)
    await verified_observation(session, observer.id, flower.id, days=1)
    # The upload category is not the verified species' category.
    await create_observation(
        session,
        user_id=observer.id,
        species_id=tree.id,
        status=ObservationStatus.VERIFIED,
        category_code="animal",
    )
    await verified_observation(session, observer.id, retired.id)
    await verified_observation(session, observer.id, deleted_only.id, deleted=True)
    await verified_observation(session, observer.id, tree.id, status=ObservationStatus.PENDING)
    other = await create_species(session, category_code="animal")
    await verified_observation(session, observer.id, other.id, status=ObservationStatus.REJECTED)

    stats = await service.discovery_stats(session, observer.id)

    assert stats.unique_species == 3
    assert dict(stats.unique_species_by_category) == {"flower": 1, "tree": 1, "rock": 1}
    assert stats.endemic_species == 1
    assert stats.verified_observations == 4


async def test_discovery_statistics_count_content_public_observations_only(
    session: AsyncSession, observer: User
) -> None:
    endemic = await create_species(session, category_code="flower", is_endemic=True)
    tree = await create_species(session, category_code="tree")
    insect = await create_species(session, category_code="insect")
    await verified_observation(
        session, observer.id, endemic.id, visibility=ContentVisibility.PRIVATE
    )
    await verified_observation(
        session, observer.id, insect.id, visibility=ContentVisibility.FOLLOWERS
    )
    await verified_observation(session, observer.id, tree.id)
    await verified_observation(
        session, observer.id, tree.id, days=1, visibility=ContentVisibility.PRIVATE
    )

    stats = await service.discovery_stats(session, observer.id)

    assert stats.unique_species == 1
    assert dict(stats.unique_species_by_category) == {"tree": 1}
    assert stats.endemic_species == 0
    assert stats.verified_observations == 1


async def test_a_user_without_discoveries_has_empty_statistics(
    session: AsyncSession, observer: User
) -> None:
    stats = await service.discovery_stats(session, observer.id)

    assert (stats.unique_species, stats.endemic_species, stats.verified_observations) == (0, 0, 0)
    assert dict(stats.unique_species_by_category) == {}
