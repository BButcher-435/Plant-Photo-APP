"""A refresh-token reuse also ends the user's access tokens (``token_version + 1``)."""

from __future__ import annotations

import asyncio

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.auth.conftest import MakeUser
from tests.integration.auth.helpers import login, me, problem, refresh, user_row


async def _login(client: httpx.AsyncClient, email: str) -> dict[str, str]:
    response = await login(client, email)
    assert response.status_code == 200, response.text
    tokens: dict[str, str] = response.json()["tokens"]
    return tokens


async def test_a_reuse_revokes_every_access_token_of_the_user(
    client: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    assert user.email is not None
    user_id = user.id
    stolen = await _login(client, user.email)
    other_device = await _login(client, user.email)
    rotated = (await refresh(client, stolen["refresh_token"])).json()["tokens"]
    assert (await me(client, rotated["access_token"])).status_code == 200
    assert (await me(client, other_device["access_token"])).status_code == 200

    replay = await refresh(client, stolen["refresh_token"])

    assert problem(replay) == (401, "refresh_token_reused")
    assert (await user_row(session, user_id)).token_version == 1
    # The thief's (or the user's) access token of the stolen chain is dead ...
    assert problem(await me(client, rotated["access_token"])) == (401, "token_revoked")
    # ... and so is the other device's, whose refresh token still works.
    assert problem(await me(client, other_device["access_token"])) == (401, "token_revoked")
    renewed = await refresh(client, other_device["refresh_token"])
    assert renewed.status_code == 200, renewed.text
    assert (await me(client, renewed.json()["tokens"]["access_token"])).status_code == 200


async def test_concurrent_reuses_both_fail_without_a_deadlock(
    client: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    assert user.email is not None
    user_id = user.id
    first = await _login(client, user.email)
    second = await _login(client, user.email)
    await refresh(client, first["refresh_token"])
    await refresh(client, second["refresh_token"])

    replays = await asyncio.wait_for(
        asyncio.gather(
            refresh(client, first["refresh_token"]), refresh(client, second["refresh_token"])
        ),
        timeout=30,
    )

    assert [problem(response) for response in replays] == [
        (401, "refresh_token_reused"),
        (401, "refresh_token_reused"),
    ]
    assert (await user_row(session, user_id)).token_version == 2
