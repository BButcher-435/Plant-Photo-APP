"""Every answer of the caller's own social collections (``/me/...``) carries
``Cache-Control: no-store`` (contract section 2), the problem documents included."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from tests.factories.auth import create_user
from tests.integration.social.helpers import API, headers

ROUTES = [
    ("GET", "/me/saved"),
    ("GET", "/me/saved?cursor=stale-cursor"),
    ("DELETE", "/me/saved/{id}"),
    ("GET", "/me/blocks"),
    ("GET", "/me/blocks?cursor=stale-cursor"),
    ("GET", "/me/follow-requests"),
    ("GET", "/me/follow-requests?limit=0"),
    ("POST", "/me/follow-requests/{id}/accept"),
    ("POST", "/me/follow-requests/{id}/decline"),
    ("DELETE", "/me/followers/{id}"),
    ("DELETE", "/me/followers/not-a-uuid"),
]


@pytest.mark.parametrize(("method", "path"), ROUTES)
async def test_every_answer_of_the_own_collections_is_never_cached(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    method: str,
    path: str,
) -> None:
    user = await create_user(session, settings=api_settings.security)
    url = f"{API}{path.format(id=uuid.uuid4())}"

    answered = await client.request(method, url, headers=headers(api_settings, user))
    anonymous = await client.request(method, url)

    assert anonymous.status_code == 401, anonymous.text
    for response in (answered, anonymous):
        assert response.headers.get("cache-control") == "no-store", (
            response.status_code,
            response.text,
        )


async def test_the_problem_codes_of_the_own_collections_are_never_cached(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    auth = headers(api_settings, user)

    stale = await client.get(f"{API}/me/saved?cursor=stale-cursor", headers=auth)
    missing_bookmark = await client.delete(f"{API}/me/saved/{uuid.uuid4()}", headers=auth)
    missing_request = await client.post(
        f"{API}/me/follow-requests/{uuid.uuid4()}/accept", headers=auth
    )

    assert (stale.status_code, stale.json()["code"]) == (422, "invalid_cursor")
    assert (missing_bookmark.status_code, missing_bookmark.json()["code"]) == (
        404,
        "bookmark_not_found",
    )
    assert (missing_request.status_code, missing_request.json()["code"]) == (
        404,
        "follow_request_not_found",
    )
    for response in (stale, missing_bookmark, missing_request):
        assert response.headers["cache-control"] == "no-store"
