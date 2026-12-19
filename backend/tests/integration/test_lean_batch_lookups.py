"""Lean batch lookups of the read paths, each equal to the richer function it stands in
for: active users (auth), restricted profiles (settings), photo variants (media) and
observation cards with their species (observations)."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.media import service as media_service
from app.modules.observations import service as observations_service
from app.modules.observations.enums import ObservationStatus
from app.modules.settings import service as settings_service
from app.modules.settings.enums import ProfileVisibility
from app.modules.species import service as species_service
from tests.factories.auth import create_user
from tests.factories.observations import create_observation
from tests.factories.settings import set_user_settings
from tests.factories.species import create_species


async def test_active_user_ids_match_the_briefs(session: AsyncSession) -> None:
    users = [await create_user(session) for _ in range(4)]
    await session.execute(
        sa.update(User).where(User.id == users[1].id).values(status=UserStatus.FROZEN)
    )
    await session.execute(
        sa.update(User).where(User.id == users[2].id).values(status=UserStatus.BANNED)
    )
    await session.commit()
    ids = [user.id for user in users]

    briefs = await auth_service.get_user_briefs(session, ids)
    active = await auth_service.active_user_ids(session, ids)

    assert active == {user_id for user_id, brief in briefs.items() if brief.is_active}
    assert active == {users[0].id, users[3].id}
    assert await auth_service.active_user_ids(session, []) == set()


async def test_restricted_profile_ids_match_the_privacy_preferences(
    session: AsyncSession,
) -> None:
    users = [await create_user(session) for _ in range(4)]
    await set_user_settings(session, users[0].id, profile_visibility=ProfileVisibility.PRIVATE)
    await set_user_settings(session, users[1].id, profile_visibility=ProfileVisibility.FOLLOWERS)
    await set_user_settings(session, users[2].id, profile_visibility=ProfileVisibility.PUBLIC)
    ids = [user.id for user in users]  # users[3] has no settings row: public

    preferences = await settings_service.privacy_preferences(session, ids)
    restricted = await settings_service.restricted_profile_ids(session, ids)

    assert restricted == {
        user_id
        for user_id, item in preferences.items()
        if item.profile_visibility is not ProfileVisibility.PUBLIC
    }
    assert restricted == {users[0].id, users[1].id}
    assert await settings_service.restricted_profile_ids(session, []) == set()


async def test_media_variants_match_the_briefs(session: AsyncSession) -> None:
    owner = await create_user(session)
    species = await create_species(session)
    observations = [
        await create_observation(
            session, user_id=owner.id, status=ObservationStatus.VERIFIED, species_id=species.id
        )
        for _ in range(3)
    ]
    media_ids = [observation.media_id for observation in observations]

    briefs = await media_service.get_media_briefs(session, media_ids)
    variants = await media_service.get_media_variants(session, media_ids)

    assert set(variants) == set(briefs) == set(media_ids)
    assert {media_id: dict(brief.variants) for media_id, brief in briefs.items()} == {
        media_id: dict(found) for media_id, found in variants.items()
    }
    assert await media_service.get_media_variants(session, []) == {}


async def test_cards_with_species_equal_the_cards_and_the_briefs(session: AsyncSession) -> None:
    owner = await create_user(session)
    flower = await create_species(session, category_code="flower")
    tree = await create_species(session, category_code="tree")
    observations = [
        await create_observation(
            session, user_id=owner.id, status=ObservationStatus.VERIFIED, species_id=species.id
        )
        for species in (flower, tree, flower)
    ]
    pending = await create_observation(session, user_id=owner.id)
    ids = [observation.id for observation in [*observations, pending]]

    cards, species = await observations_service.observation_cards_with_species(session, ids)

    assert cards == await observations_service.observation_cards(session, ids)
    assert dict(species) == await species_service.get_species_briefs(session, {flower.id, tree.id})
    assert cards[observations[1].id].category_code == "tree"

    loaded: list[set[object]] = []

    async def counting_loader(
        session: AsyncSession, wanted: object
    ) -> dict[object, species_service.SpeciesBrief]:
        loaded.append(set(wanted))  # type: ignore[call-overload]
        return await species_service.get_species_briefs(session, wanted)  # type: ignore[arg-type]

    again, _ = await observations_service.observation_cards_with_species(
        session, ids, species_briefs=counting_loader
    )
    assert again == cards
    assert loaded == [{flower.id, tree.id}]
