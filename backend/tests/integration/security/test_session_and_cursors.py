"""Session and cursor checks the existing auth and pagination tests leave open.

* ``POST /auth/reactivate`` answers an unknown address, a wrong password on a
  frozen, an active or a banned account byte-identically (docs/api.md,
  ``POST /auth/reactivate``: account state is only revealed with the right
  password), like login
  (``tests/integration/auth/test_enumeration.py``).
* A signed cursor is bound to its listing, not to its caller: replayed by
  another user it only positions that user's own, visibility-filtered list
  and never reveals the first user's items; on another listing or altered it
  is 422 ``invalid_cursor``.
* The security headers reach real API answers (token responses, 401 and 422
  problems) through the full application.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security_headers import CONTENT_SECURITY_POLICY
from app.modules.auth.enums import UserStatus
from tests.factories.auth import DEFAULT_PASSWORD, create_user
from tests.factories.observations import create_observation
from tests.integration.auth.helpers import bearer, login

API = "/api/v1"
WRONG = "Wrong-Password-2026"
BASE = datetime(2026, 5, 1, 8, 0, tzinfo=UTC)
MINE = f"{API}/observations/mine"


def _comparable(response: httpx.Response) -> tuple[int, dict[str, str], dict[str, Any]]:
    body = response.json()
    body.pop("request_id")
    headers = {
        name: value
        for name, value in response.headers.items()
        if name not in {"x-request-id", "content-length"}
    }
    return response.status_code, headers, body


async def _reactivate(client: httpx.AsyncClient, email: str, password: str) -> httpx.Response:
    return await client.post(f"{API}/auth/reactivate", json={"email": email, "password": password})


async def test_reactivation_never_tells_which_addresses_exist(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    security = api_settings.security
    frozen = await create_user(session, settings=security, status=UserStatus.FROZEN)
    active = await create_user(session, settings=security)
    banned = await create_user(session, settings=security, status=UserStatus.BANNED)
    assert frozen.email is not None
    assert active.email is not None
    assert banned.email is not None

    answers = [
        await _reactivate(client, frozen.email, WRONG),
        await _reactivate(client, "nobody-registered@example.org", WRONG),
        await _reactivate(client, "nobody-registered@example.org", DEFAULT_PASSWORD),
        await _reactivate(client, active.email, WRONG),
        await _reactivate(client, banned.email, WRONG),
        await _reactivate(client, "not an address", WRONG),
    ]

    first = _comparable(answers[0])
    assert first[0] == 401
    assert first[2]["code"] == "invalid_credentials"
    for answer in answers[1:]:
        assert _comparable(answer) == first
    # Only the right password reveals the ban (documented).
    revealed = await _reactivate(client, banned.email, DEFAULT_PASSWORD)
    assert (revealed.status_code, revealed.json()["code"]) == (403, "account_banned")


async def _token(client: httpx.AsyncClient, email: str | None) -> str:
    assert email is not None
    response = await login(client, email)
    assert response.status_code == 200, response.text
    token: str = response.json()["tokens"]["access_token"]
    return token


async def test_a_cursor_replayed_by_another_user_reveals_nothing_of_the_first(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    security = api_settings.security
    alice = await create_user(session, settings=security)
    bob = await create_user(session, settings=security)
    alice_ids = {
        str((await create_observation(session, user_id=alice.id, created_at=BASE + delta)).id)
        for delta in (timedelta(hours=1), timedelta(hours=2), timedelta(hours=3))
    }
    bob_old = await create_observation(session, user_id=bob.id, created_at=BASE)
    alice_headers = bearer(await _token(client, alice.email))
    bob_headers = bearer(await _token(client, bob.email))

    first = await client.get(MINE, params={"limit": 1}, headers=alice_headers)
    assert first.status_code == 200
    cursor = first.json()["next_cursor"]
    assert cursor is not None

    replayed = await client.get(MINE, params={"cursor": cursor}, headers=bob_headers)

    assert replayed.status_code == 200
    replayed_ids = [item["id"] for item in replayed.json()["items"]]
    assert replayed_ids == [str(bob_old.id)]
    assert not alice_ids & set(replayed_ids)


async def test_a_cursor_is_refused_on_another_listing_or_when_altered(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    alice = await create_user(session, settings=api_settings.security)
    for delta in (timedelta(hours=1), timedelta(hours=2)):
        await create_observation(session, user_id=alice.id, created_at=BASE + delta)
    headers = bearer(await _token(client, alice.email))
    cursor = (await client.get(MINE, params={"limit": 1}, headers=headers)).json()["next_cursor"]
    payload, tag = cursor.split(".")
    flipped = payload[:-1] + ("A" if payload[-1] != "A" else "B")

    answers = [
        await client.get(f"{API}/notifications", params={"cursor": cursor}, headers=headers),
        await client.get(f"{API}/journal", params={"cursor": cursor}, headers=headers),
        await client.get(MINE, params={"cursor": f"{flipped}.{tag}"}, headers=headers),
        await client.get(MINE, params={"cursor": f"{payload}."}, headers=headers),
        await client.get(MINE, params={"cursor": payload}, headers=headers),
    ]

    for answer in answers:
        assert answer.status_code == 422, answer.text
        assert answer.json()["code"] == "invalid_cursor"


async def test_real_api_answers_carry_the_security_headers(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    assert user.email is not None

    answers = [
        await login(client, user.email),
        await login(client, user.email, WRONG),
        await client.get(f"{API}/auth/me"),
        await client.get(f"{API}/auth/me", headers=bearer("not-a-token")),
        await client.post(f"{API}/auth/login", json={"email": user.email}),
    ]

    assert [answer.status_code for answer in answers] == [200, 401, 401, 401, 422]
    for answer in answers:
        assert answer.headers["x-content-type-options"] == "nosniff"
        assert answer.headers["referrer-policy"] == "no-referrer"
        assert answer.headers["x-frame-options"] == "DENY"
        assert answer.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
        assert "strict-transport-security" not in answer.headers
