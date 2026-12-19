"""The notifications endpoints: a user reads and marks only their own rows."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.pagination import cursor_codec
from app.modules.auth.models import User
from app.modules.notifications.enums import NotificationKind
from app.modules.notifications.models import Notification
from tests.factories.auth import auth_headers, create_user
from tests.factories.notifications import create_notification, notifications_of

API = "/api/v1"
BASE = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)


async def _inbox(session: AsyncSession, user: User) -> list[Notification]:
    """Five notifications, one minute apart (oldest first); the second is read."""
    rows = []
    for minute in range(5):
        rows.append(
            await create_notification(
                session,
                user_id=user.id,
                kind=NotificationKind.OBSERVATION_VERIFIED,
                payload={"observation_id": str(uuid.uuid4()), "species_id": str(uuid.uuid4())},
                created_at=BASE + timedelta(minutes=minute),
                read_at=BASE + timedelta(hours=1) if minute == 1 else None,
            )
        )
    return rows


async def test_the_inbox_lists_own_notifications_newest_first(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, recipient: User
) -> None:
    rows = await _inbox(session, recipient)
    other = await create_user(session)
    await create_notification(session, user_id=other.id)

    response = await client.get(
        f"{API}/notifications", headers=auth_headers(api_settings, recipient)
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body["items"]] == [str(row.id) for row in reversed(rows)]
    assert body["next_cursor"] is None
    newest = body["items"][0]
    assert set(newest) == {"id", "kind", "payload", "actor", "refs", "created_at", "read_at"}
    assert newest["kind"] == "observation_verified"
    assert newest["actor"] is None
    assert newest["payload"] == rows[-1].payload
    assert datetime.fromisoformat(newest["created_at"]) == BASE + timedelta(minutes=4)
    assert newest["read_at"] is None
    assert body["items"][3]["read_at"] is not None


async def test_the_inbox_pages_and_filters_unread(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, recipient: User
) -> None:
    rows = await _inbox(session, recipient)
    headers = auth_headers(api_settings, recipient)

    first = (
        await client.get(
            f"{API}/notifications", params={"unread_only": True, "limit": 2}, headers=headers
        )
    ).json()
    second = (
        await client.get(
            f"{API}/notifications",
            params={"unread_only": True, "limit": 2, "cursor": first["next_cursor"]},
            headers=headers,
        )
    ).json()

    assert [item["id"] for item in first["items"]] == [str(rows[4].id), str(rows[3].id)]
    assert [item["id"] for item in second["items"]] == [str(rows[2].id), str(rows[0].id)]
    assert second["next_cursor"] is None


async def test_notifications_created_together_page_by_id(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, recipient: User
) -> None:
    rows = [
        await create_notification(session, user_id=recipient.id, created_at=BASE) for _ in range(3)
    ]
    headers = auth_headers(api_settings, recipient)
    seen: list[str] = []
    cursor = None
    for _ in range(3):
        params: dict[str, str | int] = {"limit": 1}
        if cursor is not None:
            params["cursor"] = cursor
        body = (await client.get(f"{API}/notifications", params=params, headers=headers)).json()
        seen.extend(item["id"] for item in body["items"])
        cursor = body["next_cursor"]

    assert seen == [str(row.id) for row in sorted(rows, key=lambda row: row.id, reverse=True)]
    assert cursor is None


async def test_a_foreign_cursor_is_rejected(
    client: httpx.AsyncClient, api_settings: Settings, recipient: User
) -> None:
    foreign = cursor_codec(api_settings.security).encode("journal", [BASE, uuid.uuid4()])

    response = await client.get(
        f"{API}/notifications",
        params={"cursor": foreign},
        headers=auth_headers(api_settings, recipient),
    )

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_cursor"


async def test_the_unread_count_counts_own_unread_rows(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, recipient: User
) -> None:
    await _inbox(session, recipient)
    other = await create_user(session)
    await create_notification(session, user_id=other.id)

    response = await client.get(
        f"{API}/notifications/unread-count", headers=auth_headers(api_settings, recipient)
    )

    assert response.status_code == 200
    assert response.json() == {"count": 4}


async def test_marking_read_is_idempotent(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, recipient: User
) -> None:
    row = await create_notification(session, user_id=recipient.id)
    headers = auth_headers(api_settings, recipient)

    first = await client.post(f"{API}/notifications/{row.id}/read", headers=headers)
    (stored,) = await notifications_of(session, recipient.id)
    read_at = stored.read_at
    second = await client.post(f"{API}/notifications/{row.id}/read", headers=headers)

    assert (first.status_code, second.status_code) == (204, 204)
    assert first.content == b""
    assert read_at is not None
    (again,) = await notifications_of(session, recipient.id)
    assert again.read_at == read_at


async def test_another_users_notification_is_not_found(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, recipient: User
) -> None:
    other = await create_user(session)
    theirs = await create_notification(session, user_id=other.id)
    headers = auth_headers(api_settings, recipient)

    for notification_id in (theirs.id, uuid.uuid4()):
        response = await client.post(f"{API}/notifications/{notification_id}/read", headers=headers)
        assert response.status_code == 404
        assert response.json()["code"] == "notification_not_found"
    (untouched,) = await notifications_of(session, other.id)
    assert untouched.read_at is None


async def test_read_all_marks_only_own_unread_rows(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, recipient: User
) -> None:
    rows = await _inbox(session, recipient)
    other = await create_user(session)
    await create_notification(session, user_id=other.id)
    headers = auth_headers(api_settings, recipient)

    response = await client.post(f"{API}/notifications/read-all", headers=headers)
    repeated = await client.post(f"{API}/notifications/read-all", headers=headers)

    assert (response.status_code, repeated.status_code) == (204, 204)
    mine = {row.id: row.read_at for row in await notifications_of(session, recipient.id)}
    assert all(read_at is not None for read_at in mine.values())
    assert mine[rows[1].id] == BASE + timedelta(hours=1)
    (theirs,) = await notifications_of(session, other.id)
    assert theirs.read_at is None
    count = await client.get(f"{API}/notifications/unread-count", headers=headers)
    assert count.json() == {"count": 0}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/notifications"),
        ("GET", "/notifications/unread-count"),
        ("POST", "/notifications/read-all"),
        ("POST", f"/notifications/{uuid.UUID(int=1)}/read"),
    ],
)
async def test_every_route_needs_authentication(
    client: httpx.AsyncClient, method: str, path: str
) -> None:
    response = await client.request(method, f"{API}{path}")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Bearer")
