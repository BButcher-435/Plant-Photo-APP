"""``GET /api/v1/map/recent`` user objects follow the profile visibility rule
per viewer, after the shared card cache."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings, Settings
from app.modules.map.consumers import MapDeps
from app.modules.settings.enums import ProfileVisibility
from app.modules.social.enums import FollowStatus
from tests.factories.auth import auth_headers, create_user
from tests.factories.settings import set_user_settings
from tests.factories.social import follow
from tests.factories.species import create_species
from tests.integration.map.helpers import MAP_API, near_cell, verified_observation


@pytest.mark.parametrize("visibility", [ProfileVisibility.FOLLOWERS, ProfileVisibility.PRIVATE])
async def test_a_restricted_profile_is_named_only_to_itself_and_its_followers(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
    api_settings: Settings,
    *,
    visibility: ProfileVisibility,
) -> None:
    owner = await create_user(session, settings=fast_security, username="gizli_gozlemci")
    follower = await create_user(session, settings=fast_security)
    requester = await create_user(session, settings=fast_security)
    stranger = await create_user(session, settings=fast_security)
    await follow(session, follower.id, owner.id)
    await follow(session, requester.id, owner.id, status=FollowStatus.PENDING)
    await set_user_settings(session, owner.id, profile_visibility=visibility)
    species = await create_species(session)
    observation = await verified_observation(
        session, map_deps, user_id=owner.id, species_id=species.id
    )

    async def user_seen_by(headers: dict[str, str]) -> object:
        response = await client.get(
            f"{MAP_API}/recent", params={"near": near_cell()}, headers=headers
        )
        assert response.status_code == 200, response.text
        (card,) = response.json()["items"]
        assert card["observation_id"] == str(observation.id)
        return card["user"]

    hidden = [
        await user_seen_by({}),
        await user_seen_by(auth_headers(api_settings, stranger)),
        await user_seen_by(auth_headers(api_settings, requester)),
    ]
    shown = [
        await user_seen_by(auth_headers(api_settings, follower)),
        await user_seen_by(auth_headers(api_settings, owner)),
    ]

    assert hidden == [None, None, None]
    for user in shown:
        assert isinstance(user, dict)
        assert (user["id"], user["username"]) == (str(owner.id), "gizli_gozlemci")
