"""The review scope predicate, shared by queue, detail and decision.

``status = 'expert_review' AND deleted_at IS NULL AND (category_code IS NULL
OR category_code IN <specialties>)`` and not the caller's own observation;
experts without specialties see only uncategorised observations (fail
closed); only the ``observation:review`` permission (experts) gets in.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility, UserRole
from app.modules.auth import service as auth_service
from app.modules.observations.enums import ObservationStatus
from tests.factories.observations import create_observation
from tests.factories.review import create_review_observation
from tests.factories.species import create_species
from tests.integration.observations.conftest import Account, make_account
from tests.integration.observations.review.conftest import MakeExpert

URL = "/api/v1/review"


async def _queue_ids(client: httpx.AsyncClient, account: Account) -> set[uuid.UUID]:
    response = await client.get(f"{URL}/queue", headers=account.headers)
    assert response.status_code == 200, response.text
    return {uuid.UUID(item["observation_id"]) for item in response.json()["items"]}


async def _detail_status(
    client: httpx.AsyncClient, account: Account, observation_id: uuid.UUID
) -> tuple[int, str | None]:
    response = await client.get(f"{URL}/observations/{observation_id}", headers=account.headers)
    return response.status_code, response.json().get("code")


async def _decision_status(
    client: httpx.AsyncClient, account: Account, observation_id: uuid.UUID
) -> tuple[int, str | None]:
    response = await client.post(
        f"{URL}/observations/{observation_id}/decision",
        headers=account.headers,
        json={"action": "reject", "rejection_reason": "other", "version_id": 1},
    )
    return response.status_code, response.json().get("code")


async def test_an_expert_sees_their_categories_and_uncategorised_observations(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    make_expert: MakeExpert,
) -> None:
    expert = await make_expert(specialties=("flower", "tree"))
    flower = await create_review_observation(session, user_id=observer.id, category_code="flower")
    tree = await create_review_observation(session, user_id=observer.id, category_code="tree")
    uncategorised = await create_review_observation(
        session, user_id=observer.id, category_code=None
    )
    insect = await create_review_observation(session, user_id=observer.id, category_code="insect")

    assert await _queue_ids(client, expert) == {flower.id, tree.id, uncategorised.id}
    for visible in (flower, tree, uncategorised):
        assert (await _detail_status(client, expert, visible.id))[0] == 200
    assert await _detail_status(client, expert, insect.id) == (404, "observation_not_found")
    assert await _decision_status(client, expert, insect.id) == (404, "observation_not_found")


async def test_an_expert_without_specialties_sees_only_uncategorised_observations(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, generalist: Account
) -> None:
    flower = await create_review_observation(session, user_id=observer.id, category_code="flower")
    uncategorised = await create_review_observation(
        session, user_id=observer.id, category_code=None
    )

    assert await _queue_ids(client, generalist) == {uncategorised.id}
    assert await _detail_status(client, generalist, flower.id) == (404, "observation_not_found")
    assert await _decision_status(client, generalist, flower.id) == (404, "observation_not_found")
    assert (await _detail_status(client, generalist, uncategorised.id))[0] == 200


async def test_revoking_a_specialty_narrows_access_at_once(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)
    assert await _queue_ids(client, expert) == {observation.id}

    assert await auth_service.revoke_specialty(session, expert.id, "flower")
    await session.commit()

    assert await _queue_ids(client, expert) == set()
    assert await _detail_status(client, expert, observation.id) == (404, "observation_not_found")
    assert await _decision_status(client, expert, observation.id) == (
        404,
        "observation_not_found",
    )


@pytest.mark.parametrize(
    "status",
    [
        ObservationStatus.PENDING,
        ObservationStatus.PROCESSING,
        ObservationStatus.VERIFIED,
        ObservationStatus.REJECTED,
    ],
)
async def test_observations_in_other_statuses_are_out_of_scope(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    expert: Account,
    status: ObservationStatus,
) -> None:
    species_id = (
        (await create_species(session)).id if status is ObservationStatus.VERIFIED else None
    )
    observation = await create_observation(
        session,
        user_id=observer.id,
        status=status,
        species_id=species_id,
        category_code="flower",
    )

    assert await _queue_ids(client, expert) == set()
    assert await _detail_status(client, expert, observation.id) == (404, "observation_not_found")
    assert await _decision_status(client, expert, observation.id) == (
        404,
        "observation_not_found",
    )


async def test_deleted_and_unknown_observations_are_not_found(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    deleted = await create_review_observation(session, user_id=observer.id, deleted=True)

    assert await _queue_ids(client, expert) == set()
    for observation_id in (deleted.id, uuid.uuid4()):
        assert await _detail_status(client, expert, observation_id) == (
            404,
            "observation_not_found",
        )
        assert await _decision_status(client, expert, observation_id) == (
            404,
            "observation_not_found",
        )


async def test_private_content_in_expert_review_is_reviewable(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    # The scope predicate does not depend on the content visibility: a
    # private observation still needs its species decided (for its owner).
    observation = await create_review_observation(
        session, user_id=observer.id, visibility=ContentVisibility.PRIVATE
    )

    assert await _queue_ids(client, expert) == {observation.id}
    assert (await _detail_status(client, expert, observation.id))[0] == 200


async def test_experts_never_review_their_own_observations(
    client: httpx.AsyncClient, session: AsyncSession, expert: Account, other_expert: Account
) -> None:
    own = await create_review_observation(session, user_id=expert.id)

    assert await _queue_ids(client, expert) == set()
    assert await _detail_status(client, expert, own.id) == (403, "own_observation")
    assert await _decision_status(client, expert, own.id) == (403, "own_observation")
    # Another expert with the specialty may review it.
    assert await _queue_ids(client, other_expert) == {own.id}


async def test_the_own_observation_check_follows_the_scope_check(
    client: httpx.AsyncClient, session: AsyncSession, expert: Account
) -> None:
    # Outside the scope (another category, or decided) the answer is 404 even
    # for the expert's own observation: the scope check comes first.
    other_category = await create_review_observation(
        session, user_id=expert.id, category_code="insect"
    )
    decided = await create_observation(
        session, user_id=expert.id, status=ObservationStatus.REJECTED, category_code="flower"
    )

    for observation_id in (other_category.id, decided.id):
        assert await _detail_status(client, expert, observation_id) == (
            404,
            "observation_not_found",
        )
        assert await _decision_status(client, expert, observation_id) == (
            404,
            "observation_not_found",
        )


@pytest.mark.parametrize("role", [UserRole.USER, UserRole.MODERATOR])
async def test_only_experts_may_review(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    observer: Account,
    role: UserRole,
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)
    account = await make_account(session, api_settings, role=role, specialties=("flower",))

    responses = [
        await client.get(f"{URL}/queue", headers=account.headers),
        await client.get(f"{URL}/observations/{observation.id}", headers=account.headers),
        await client.post(
            f"{URL}/observations/{observation.id}/decision",
            headers=account.headers,
            json={"action": "approve", "version_id": 1},
        ),
    ]

    assert [response.status_code for response in responses] == [403, 403, 403]
    assert {response.json()["code"] for response in responses} == {"permission_denied"}


async def test_anonymous_callers_are_asked_to_authenticate(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)

    responses = [
        await client.get(f"{URL}/queue"),
        await client.get(f"{URL}/observations/{observation.id}"),
        await client.post(
            f"{URL}/observations/{observation.id}/decision",
            json={"action": "approve", "version_id": 1},
        ),
    ]

    assert [response.status_code for response in responses] == [401, 401, 401]
    assert all(response.headers["WWW-Authenticate"].startswith("Bearer") for response in responses)
