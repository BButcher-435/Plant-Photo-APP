"""Phase 4 observation rules: the read rule with follows and blocks, observer
objects of restricted profiles, the ``observation-write`` limiter, note
moderation, and the service functions the social and moderation modules use."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.enums import ContentVisibility
from app.core.errors import RateLimitedError
from app.core.limits import enforce_user_limit
from app.core.moderation import ContentSurface
from app.core.viewer import ANONYMOUS_VIEWER, ViewerRelations
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.media.enums import MediaStatus
from app.modules.observations import router as observations_router
from app.modules.observations import service
from app.modules.observations.enums import ObservationStatus
from app.modules.settings.enums import ProfileVisibility
from app.modules.social.enums import FollowStatus
from tests import moderation_doubles
from tests.factories.media import create_processed_media
from tests.factories.moderation import REJECT_ALL_TEXT, UNAVAILABLE_TEXT, with_moderation
from tests.factories.observations import create_observation, submission_body
from tests.factories.settings import set_user_settings
from tests.factories.social import block, follow
from tests.factories.species import create_species
from tests.integration.observations.conftest import Account, make_account
from tests.integration.observations.helpers import (
    count_observations,
    load_media,
    outbox_events,
)

URL = "/api/v1/observations"


@pytest.fixture
def text_rules() -> list[str]:
    return []


@pytest.fixture
def api_settings(api_settings: Settings, text_rules: list[str]) -> Settings:
    return with_moderation(api_settings, text_rules=text_rules)


@pytest.fixture(autouse=True)
def _reset_doubles() -> Iterator[None]:
    moderation_doubles.reset()
    yield
    moderation_doubles.reset()


async def _verified(
    session: AsyncSession, owner: Account, visibility: ContentVisibility
) -> uuid.UUID:
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=owner.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        visibility=visibility,
    )
    return observation.id


async def _status(
    client: httpx.AsyncClient, observation_id: uuid.UUID, account: Account | None
) -> int:
    headers = account.headers if account is not None else {}
    return (await client.get(f"{URL}/{observation_id}", headers=headers)).status_code


# --- The read rule ---------------------------------------------------------------------


async def test_followers_only_content_is_shown_to_accepted_followers(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    observer: Account,
    stranger: Account,
) -> None:
    observation_id = await _verified(session, observer, ContentVisibility.FOLLOWERS)
    follower = await make_account(session, api_settings)
    requester = await make_account(session, api_settings)
    await follow(session, follower.id, observer.id)
    await follow(session, requester.id, observer.id, status=FollowStatus.PENDING)

    statuses = [
        await _status(client, observation_id, account)
        for account in (observer, follower, requester, stranger, None)
    ]

    assert statuses == [200, 200, 404, 404, 404]


async def test_followers_lose_access_while_the_observer_is_not_active(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    observer: Account,
) -> None:
    observation_id = await _verified(session, observer, ContentVisibility.FOLLOWERS)
    follower = await make_account(session, api_settings)
    await follow(session, follower.id, observer.id)
    await session.execute(
        sa.update(User).where(User.id == observer.id).values(status=UserStatus.FROZEN)
    )
    await session.commit()

    assert await _status(client, observation_id, follower) == 404


@pytest.mark.parametrize("direction", ["viewer_blocks", "observer_blocks"])
async def test_a_block_in_either_direction_hides_public_content(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    stranger: Account,
    direction: str,
) -> None:
    observation_id = await _verified(session, observer, ContentVisibility.PUBLIC)
    if direction == "viewer_blocks":
        await block(session, stranger.id, observer.id)
    else:
        await block(session, observer.id, stranger.id)

    assert await _status(client, observation_id, stranger) == 404
    assert await _status(client, observation_id, None) == 200
    assert await _status(client, observation_id, observer) == 200


async def test_the_observer_of_a_restricted_profile_is_shown_only_to_followers(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    observer: Account,
    stranger: Account,
) -> None:
    observation_id = await _verified(session, observer, ContentVisibility.PUBLIC)
    follower = await make_account(session, api_settings)
    await follow(session, follower.id, observer.id)
    await set_user_settings(session, observer.id, profile_visibility=ProfileVisibility.PRIVATE)

    async def user_of(account: Account | None) -> object:
        headers = account.headers if account is not None else {}
        response = await client.get(f"{URL}/{observation_id}", headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["user"]

    assert await user_of(stranger) is None
    assert await user_of(None) is None
    for account in (follower, observer):
        user = await user_of(account)
        assert isinstance(user, dict)
        assert user == {
            "id": str(observer.id),
            "username": observer.username,
            "display_name": "Gözlemci",
            "avatar_url": None,
        }


# --- Service functions -----------------------------------------------------------------


async def test_viewable_ids_and_cards_follow_the_same_rule(
    session: AsyncSession, api_settings: Settings, observer: Account, stranger: Account
) -> None:
    public = await _verified(session, observer, ContentVisibility.PUBLIC)
    followers = await _verified(session, observer, ContentVisibility.FOLLOWERS)
    private = await _verified(session, observer, ContentVisibility.PRIVATE)
    pending = (await create_observation(session, user_id=observer.id)).id
    deleted = (await create_observation(session, user_id=observer.id, deleted=True)).id
    ids = [public, followers, private, pending, deleted, uuid.uuid4()]
    follower = ViewerRelations(
        user_id=stranger.id, followee_ids=frozenset({observer.id}), blocked_ids=frozenset()
    )
    blocked = ViewerRelations(
        user_id=stranger.id, followee_ids=frozenset(), blocked_ids=frozenset({observer.id})
    )
    owner = ViewerRelations(user_id=observer.id, followee_ids=frozenset(), blocked_ids=frozenset())
    expected = {
        ANONYMOUS_VIEWER: {public},
        follower: {public, followers},
        blocked: set(),
        owner: {public, followers, private, pending},
    }

    for viewer, visible in expected.items():
        assert await service.viewable_observation_ids(session, viewer, ids) == visible
        assert set(await service.cards_visible_to(session, viewer, ids)) == visible
    assert await service.viewable_observation_ids(session, ANONYMOUS_VIEWER, []) == set()
    await session.commit()


async def test_a_moderator_removal_deletes_once_and_hides_the_photo(
    session: AsyncSession, worker_resources: Settings, observer: Account
) -> None:
    species = await create_species(session)
    processed = await create_processed_media(
        session,
        owner_id=observer.id,
        seed=91,
        settings=worker_resources,
        visibility=ContentVisibility.PUBLIC,
    )
    observation = await create_observation(
        session,
        user_id=observer.id,
        media_id=processed.media_id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
    )
    now = datetime.now(UTC)

    owner_id = await service.remove_by_moderator(session, observation.id, now=now)
    again = await service.remove_by_moderator(session, observation.id, now=now)
    unknown = await service.remove_by_moderator(session, uuid.uuid4(), now=now)
    await session.commit()
    moved = await service.sync_media_visibility(db.sessionmaker, observation.id)

    assert (owner_id, again, unknown) == (observer.id, None, None)
    assert [
        event.payload["observation_id"]
        for event in await outbox_events(session, "observation.deleted")
    ] == [str(observation.id)]
    assert moved is True
    assert await service.sync_media_visibility(db.sessionmaker, observation.id) is False
    assert (
        service.desired_media_visibility(
            status=ObservationStatus.VERIFIED, visibility=ContentVisibility.PUBLIC, deleted=True
        )
        is ContentVisibility.PRIVATE
    )


# --- The write limiter -----------------------------------------------------------------


async def test_the_121st_write_of_the_hour_is_refused_before_any_write(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    observer: Account,
    uploaded_media: uuid.UUID,
) -> None:
    rule = api_settings.observations.write_limit
    assert (rule.limit, rule.window_seconds) == (120, 3600)
    for _ in range(rule.limit):
        await enforce_user_limit(observations_router.WRITE_LIMITER, rule, observer.id)

    response = await client.post(
        URL, json=submission_body(uploaded_media), headers=observer.headers
    )

    assert response.status_code == 429
    assert response.json()["code"] == "rate_limited"
    assert int(response.headers["retry-after"]) >= 1
    assert await count_observations(session) == 0
    assert (await load_media(session, uploaded_media)).status is MediaStatus.UPLOADED


async def test_deleting_is_never_limited(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    observer: Account,
) -> None:
    observation = await create_observation(session, user_id=observer.id)
    rule = api_settings.observations.write_limit
    for _ in range(rule.limit):
        await enforce_user_limit(observations_router.WRITE_LIMITER, rule, observer.id)
    with pytest.raises(RateLimitedError):
        await enforce_user_limit(observations_router.WRITE_LIMITER, rule, observer.id)

    response = await client.delete(f"{URL}/{observation.id}", headers=observer.headers)

    assert response.status_code == 204


# --- Note moderation -------------------------------------------------------------------


@pytest.mark.parametrize("text_rules", [[REJECT_ALL_TEXT]])
async def test_a_refused_note_stores_nothing(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    uploaded_media: uuid.UUID,
) -> None:
    response = await client.post(
        URL, json=submission_body(uploaded_media, note="Uygunsuz not"), headers=observer.headers
    )

    assert response.status_code == 422
    assert response.json()["code"] == "content_rejected"
    assert await count_observations(session) == 0
    assert (await load_media(session, uploaded_media)).status is MediaStatus.UPLOADED
    (subject,) = moderation_doubles.RejectAllText.seen
    assert (subject.surface, subject.author_id, subject.text) == (
        ContentSurface.OBSERVATION_NOTE,
        observer.id,
        "Uygunsuz not",
    )


@pytest.mark.parametrize("text_rules", [[REJECT_ALL_TEXT]])
async def test_a_submission_without_a_note_is_not_moderated(
    client: httpx.AsyncClient, observer: Account, uploaded_media: uuid.UUID
) -> None:
    response = await client.post(
        URL, json=submission_body(uploaded_media, note=None), headers=observer.headers
    )

    assert response.status_code == 202, response.text
    assert moderation_doubles.RejectAllText.seen == []


@pytest.mark.parametrize("text_rules", [[UNAVAILABLE_TEXT]])
async def test_an_unavailable_moderation_service_is_503(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    uploaded_media: uuid.UUID,
) -> None:
    response = await client.post(
        URL, json=submission_body(uploaded_media), headers=observer.headers
    )

    assert response.status_code == 503
    assert response.json()["code"] == "moderation_unavailable"
    assert await count_observations(session) == 0
