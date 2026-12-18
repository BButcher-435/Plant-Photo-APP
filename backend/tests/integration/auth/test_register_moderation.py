"""Registration moderates the username and display name (surface ``identity``)
before hashing and any write."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.moderation import ContentSurface
from app.modules.auth.models import User
from tests import moderation_doubles
from tests.factories.auth import DEFAULT_PASSWORD, unique_email, unique_username
from tests.factories.moderation import (
    REJECT_ALL_TEXT,
    REVIEW_ALL_TEXT,
    UNAVAILABLE_TEXT,
    with_moderation,
)
from tests.integration.auth.helpers import AUTH, problem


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


async def _users(session: AsyncSession) -> int:
    count = await session.scalar(sa.select(sa.func.count()).select_from(User))
    await session.commit()
    return int(count or 0)


def _body(**extra: str) -> dict[str, str]:
    return {
        "email": unique_email(),
        "password": DEFAULT_PASSWORD,
        "username": unique_username(),
        **extra,
    }


@pytest.mark.parametrize("text_rules", [[REJECT_ALL_TEXT]])
async def test_a_refused_name_creates_nothing(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    body = _body(display_name="Doğa Sever")

    response = await client.post(f"{AUTH}/register", json=body)

    assert problem(response) == (422, "content_rejected")
    assert response.json()["rule"] == "reject_all_text"
    assert response.json()["finding_code"] == "reject_all_text_hit"
    assert await _users(session) == 0
    seen = moderation_doubles.RejectAllText.seen
    assert [subject.surface for subject in seen] == [ContentSurface.IDENTITY]
    assert seen[0].author_id is None
    assert seen[0].text == body["username"]


@pytest.mark.parametrize("text_rules", [[UNAVAILABLE_TEXT]])
async def test_an_unavailable_moderation_service_is_503(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    response = await client.post(f"{AUTH}/register", json=_body())

    assert problem(response) == (503, "moderation_unavailable")
    assert response.headers["retry-after"] == "30"
    assert await _users(session) == 0


@pytest.mark.parametrize("text_rules", [[REVIEW_ALL_TEXT]])
async def test_a_name_held_for_review_is_refused(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    # REVIEW is refused like REJECT on registration (nothing to hold).
    response = await client.post(f"{AUTH}/register", json=_body(display_name="Ayşe"))

    assert problem(response) == (422, "content_rejected")
    assert await _users(session) == 0


async def test_registration_without_rules_passes(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    response = await client.post(f"{AUTH}/register", json=_body(display_name="Ayşe"))

    assert response.status_code == 201, response.text
    assert await _users(session) == 1
