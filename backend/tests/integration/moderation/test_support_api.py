"""Support tickets (contract 9.9, 15.7; decision D54): users, moderators, limits, notifications."""

# Turkish test texts: the dotless i is a real letter.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import UserRole
from app.events.models import OutboxEvent
from app.modules.notifications.enums import NotificationKind
from app.modules.settings.enums import SupportCategory, TicketStatus
from app.modules.settings.models import SupportTicket
from tests.factories.notifications import notifications_of
from tests.factories.settings import create_ticket
from tests.integration.moderation.helpers import API, Actor, ActorFactory, moderator, problem
from tests.privacy import assert_no_personal_data

TICKETS = f"{API}/support/tickets"
ADMIN = f"{API}/admin/support/tickets"
BODY = "Gözlemim iki gündür uzman incelemesinde bekliyor."


async def _create(
    client: httpx.AsyncClient,
    actor: Actor,
    *,
    category: str = "verification",
    subject: str = "Uzman incelemesi",
    body: str = BODY,
    expect: int = 201,
) -> dict[str, Any]:
    response = await client.post(
        TICKETS,
        json={"category": category, "subject": subject, "body": body},
        headers=actor.headers,
    )
    assert response.status_code == expect, response.text
    created: dict[str, Any] = response.json()
    return created


async def _tickets(session: AsyncSession) -> int:
    await session.commit()
    count = await session.scalar(sa.select(sa.func.count()).select_from(SupportTicket))
    return int(count or 0)


# --- Users ----------------------------------------------------------------------------------


async def test_a_user_opens_reads_and_closes_a_ticket(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    user = await actors()

    created = await _create(client, user, subject="  Uzman incelemesi  ")
    detail = await client.get(f"{TICKETS}/{created['id']}", headers=user.headers)
    closed = await client.post(f"{TICKETS}/{created['id']}/close", headers=user.headers)
    again = await client.post(f"{TICKETS}/{created['id']}/close", headers=user.headers)

    assert set(created) == {
        "id",
        "category",
        "subject",
        "body",
        "status",
        "response",
        "responded_at",
        "resolved_at",
        "created_at",
        "updated_at",
    }
    assert (created["subject"], created["status"], created["response"]) == (
        "Uzman incelemesi",
        "open",
        None,
    )
    assert detail.json() == created
    assert detail.headers["cache-control"] == "no-store"
    assert closed.json()["status"] == "closed"
    assert closed.json()["resolved_at"] is not None
    assert again.json() == closed.json()


async def test_own_tickets_are_listed_newest_first(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    user, other = await actors(), await actors()
    ids = [(await _create(client, user, subject=f"Konu {index}"))["id"] for index in range(3)]
    await _create(client, other)
    await client.post(f"{TICKETS}/{ids[0]}/close", headers=user.headers)

    first = await client.get(TICKETS, params={"limit": 2}, headers=user.headers)
    rest = await client.get(
        TICKETS, params={"cursor": first.json()["next_cursor"]}, headers=user.headers
    )
    closed = await client.get(TICKETS, params={"status": "closed"}, headers=user.headers)

    listed = [item["id"] for item in first.json()["items"] + rest.json()["items"]]
    assert listed == list(reversed(ids))
    assert [item["id"] for item in closed.json()["items"]] == [ids[0]]


async def test_another_users_ticket_is_not_found(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    owner, other = await actors(), await actors()
    ticket = await create_ticket(session, user_id=owner.id)

    for response in (
        await client.get(f"{TICKETS}/{ticket.id}", headers=other.headers),
        await client.post(f"{TICKETS}/{ticket.id}/close", headers=other.headers),
        await client.get(f"{TICKETS}/{uuid.uuid4()}", headers=owner.headers),
    ):
        assert problem(response) == (404, "ticket_not_found")
        assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "payload",
    [
        {"subject": "ab"},
        {"subject": "satır\nkırılımı"},
        {"body": "kısa"},
        {"body": "x" * 5001},
        {"category": "billing"},
        {"body": "Gizli\u202eyön değişimi içeren metin"},
    ],
)
async def test_invalid_tickets_store_nothing(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory, payload: dict[str, Any]
) -> None:
    user = await actors()

    response = await client.post(
        TICKETS,
        json={"category": "other", "subject": "Bir konu", "body": BODY, **payload},
        headers=user.headers,
    )

    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert await _tickets(session) == 0


async def test_the_ticket_limiter(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    user = await actors()
    limit = api_settings.support.ticket_limit.limit
    for index in range(limit):
        await _create(client, user, subject=f"Talep {index}")

    response = await client.post(
        TICKETS,
        json={"category": "bug", "subject": "Bir talep daha", "body": BODY},
        headers=user.headers,
    )

    assert limit == 5
    assert problem(response) == (429, "rate_limited")
    assert int(response.headers["retry-after"]) > 0
    assert await _tickets(session) == limit


@pytest.mark.parametrize(
    "support_overrides",
    [{"max_open_tickets": 2, "ticket_limit": {"limit": 50, "window_seconds": 3600}}],
)
async def test_the_open_ticket_cap(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    user = await actors()
    first = await _create(client, user, subject="Birinci")
    await _create(client, user, subject="İkinci")

    capped = await client.post(
        TICKETS, json={"category": "bug", "subject": "Üçüncü", "body": BODY}, headers=user.headers
    )
    await client.post(f"{TICKETS}/{first['id']}/close", headers=user.headers)
    after_close = await _create(client, user, subject="Üçüncü")

    assert problem(capped) == (409, "too_many_open_tickets")
    assert after_close["status"] == "open"
    assert await _tickets(session) == 3


async def test_the_31st_close_within_an_hour_is_rate_limited(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    user = await actors()
    ticket = await create_ticket(session, user_id=user.id)
    limit = api_settings.support.close_limit.limit
    for _ in range(limit):
        response = await client.post(f"{TICKETS}/{ticket.id}/close", headers=user.headers)
        assert response.status_code == 200

    response = await client.post(f"{TICKETS}/{ticket.id}/close", headers=user.headers)

    assert limit == 30
    assert problem(response) == (429, "rate_limited")
    assert int(response.headers["retry-after"]) > 0


# --- Moderators -----------------------------------------------------------------------------


async def test_moderators_list_tickets_oldest_first_with_filters(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    user = await actors(username="destek_isteyen")
    mod = await moderator(session, api_settings)
    first = await create_ticket(session, user_id=user.id, category=SupportCategory.BUG)
    second = await create_ticket(session, user_id=user.id, category=SupportCategory.ACCOUNT)
    third = await create_ticket(
        session, user_id=user.id, category=SupportCategory.BUG, status=TicketStatus.RESOLVED
    )

    every = await client.get(ADMIN, headers=mod.headers)
    bugs = await client.get(ADMIN, params={"category": "bug"}, headers=mod.headers)
    resolved = await client.get(ADMIN, params={"status": "resolved"}, headers=mod.headers)
    paged = await client.get(ADMIN, params={"limit": 1}, headers=mod.headers)
    next_page = await client.get(
        ADMIN, params={"cursor": paged.json()["next_cursor"], "limit": 1}, headers=mod.headers
    )

    assert every.headers["cache-control"] == "no-store"
    assert [item["id"] for item in every.json()["items"]] == [
        str(first.id),
        str(second.id),
        str(third.id),
    ]
    assert [item["id"] for item in bugs.json()["items"]] == [str(first.id), str(third.id)]
    assert [item["id"] for item in resolved.json()["items"]] == [str(third.id)]
    assert [item["id"] for item in next_page.json()["items"]] == [str(second.id)]
    item = every.json()["items"][0]
    assert item["user"] == {
        "id": str(user.id),
        "username": "destek_isteyen",
        "role": "user",
        "status": "active",
    }
    assert item["handled_by"] is None
    assert_no_personal_data(every.json(), emails=[user.user.email or "", mod.user.email or ""])


async def test_an_answer_is_shown_to_the_owner_and_notifies_them(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
    drain: Callable[[], Awaitable[int]],
) -> None:
    user = await actors()
    mod = await moderator(session, api_settings)
    created = await _create(client, user)

    updated = await client.patch(
        f"{ADMIN}/{created['id']}",
        json={"status": "resolved", "response": " İnceleme tamamlandı, teşekkürler. "},
        headers=mod.headers,
    )
    await drain()

    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert (body["status"], body["response"]) == ("resolved", "İnceleme tamamlandı, teşekkürler.")
    assert body["responded_at"] is not None and body["resolved_at"] is not None
    assert body["handled_by"]["id"] == str(mod.id)
    seen = (await client.get(f"{TICKETS}/{created['id']}", headers=user.headers)).json()
    assert seen["response"] == "İnceleme tamamlandı, teşekkürler."
    (notification,) = await notifications_of(session, user.id)
    assert notification.kind is NotificationKind.SUPPORT_TICKET_ANSWERED
    assert notification.payload == {"ticket_id": created["id"], "status": "resolved"}
    await session.commit()
    payloads = await session.scalars(
        sa.select(OutboxEvent.payload).where(OutboxEvent.event_type == "support.ticket_answered")
    )
    (payload,) = list(payloads)
    assert "response" not in payload and "İnceleme" not in str(payload)


async def test_a_status_change_without_an_answer_records_no_event(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    user = await actors()
    mod = await moderator(session, api_settings)
    ticket = await create_ticket(session, user_id=user.id)

    updated = await client.patch(
        f"{ADMIN}/{ticket.id}", json={"status": "in_progress"}, headers=mod.headers
    )

    assert updated.json()["status"] == "in_progress"
    assert updated.json()["resolved_at"] is None
    await session.commit()
    count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(OutboxEvent)
        .where(OutboxEvent.event_type == "support.ticket_answered")
    )
    assert count == 0


async def test_closed_tickets_and_empty_updates(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    user = await actors()
    mod = await moderator(session, api_settings)
    closed = await create_ticket(session, user_id=user.id, status=TicketStatus.CLOSED)
    open_ticket = await create_ticket(session, user_id=user.id)

    on_closed = await client.patch(
        f"{ADMIN}/{closed.id}", json={"response": "Geç kalan yanıt"}, headers=mod.headers
    )
    empty = await client.patch(f"{ADMIN}/{open_ticket.id}", json={}, headers=mod.headers)
    nulls = await client.patch(
        f"{ADMIN}/{open_ticket.id}", json={"status": None}, headers=mod.headers
    )
    reopen = await client.patch(
        f"{ADMIN}/{open_ticket.id}", json={"status": "open"}, headers=mod.headers
    )
    unknown = await client.patch(
        f"{ADMIN}/{uuid.uuid4()}", json={"status": "closed"}, headers=mod.headers
    )

    assert problem(on_closed) == (409, "ticket_closed")
    assert problem(empty) == (422, "empty_update")
    assert nulls.status_code == 422
    assert reopen.status_code == 422
    assert problem(unknown) == (404, "ticket_not_found")


async def test_only_moderators_handle_tickets(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    owner = await actors()
    ticket = await create_ticket(session, user_id=owner.id)
    for role in (UserRole.USER, UserRole.EXPERT):
        actor = await actors(role=role)
        for response in (
            await client.get(ADMIN, headers=actor.headers),
            await client.get(f"{ADMIN}/{ticket.id}", headers=actor.headers),
            await client.patch(
                f"{ADMIN}/{ticket.id}", json={"status": "closed"}, headers=actor.headers
            ),
        ):
            assert problem(response) == (403, "permission_denied")
    assert (await client.get(ADMIN)).status_code == 401
    assert (await client.get(TICKETS)).status_code == 401


async def test_a_moderator_reads_one_ticket(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    owner = await actors()
    mod = await moderator(session, api_settings)
    ticket = await create_ticket(session, user_id=owner.id, body=BODY)

    response = await client.get(f"{ADMIN}/{ticket.id}", headers=mod.headers)
    missing = await client.get(f"{ADMIN}/{uuid.uuid4()}", headers=mod.headers)

    assert response.status_code == 200
    assert (response.json()["body"], response.json()["user"]["id"]) == (BODY, str(owner.id))
    assert problem(missing) == (404, "ticket_not_found")
