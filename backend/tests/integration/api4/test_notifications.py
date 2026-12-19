"""Notifications render their references; announcements are broadcast (contract 16.8).

``refs`` names the species, badge, contest and announcement of a payload,
one batched query per kind and page, ``null`` once the target is gone or
hidden. Publishing an announcement with ``notify`` records
``announcement.published``; the ``notifications`` consumer then tells every
active user who accepts the kind, in batches, at most once per announcement.
"""

# Turkish names and places: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.enums import UserRole
from app.events.models import OutboxEvent
from app.events.publisher import build_envelope
from app.modules.auth.enums import UserStatus
from app.modules.badges.models import Badge
from app.modules.contests.enums import AnnouncementKind, ContestStatus
from app.modules.contests.models import Announcement, Contest
from app.modules.notifications import consumers
from app.modules.notifications.consumers import HandlingOutcome, NotificationDeps, handle
from app.modules.notifications.enums import NotificationKind
from tests.factories.badges import create_badge
from tests.factories.contests import create_contest
from tests.factories.notifications import create_notification, notifications_of
from tests.factories.settings import set_user_settings
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.api4.helpers import API, Account, AccountFactory, counted_statements
from tests.logs import capture_module_logs

BATCH_SIZE: Final = 2
ANNOUNCEMENT_EVENT: Final = "announcement.published"


@pytest.fixture
def deps(worker_resources: Settings) -> NotificationDeps:
    """The consumer on the process-wide database, two users per broadcast batch."""
    notifications = worker_resources.notifications.model_copy(
        update={"broadcast_batch_size": BATCH_SIZE}
    )
    return NotificationDeps(
        session_factory=db.sessionmaker,
        settings=worker_resources.model_copy(update={"notifications": notifications}),
    )


async def _announcement(
    session: AsyncSession,
    *,
    published_at: datetime | None,
    expires_at: datetime | None = None,
    title: str = "Spil Dağı bahar gezisi",
) -> Announcement:
    item = Announcement(
        title=title,
        body="Toplanma saati 08.00.",
        kind=AnnouncementKind.EVENT,
        published_at=published_at,
        expires_at=expires_at,
    )
    session.add(item)
    await session.commit()
    return item


async def _refs(client: httpx.AsyncClient, user: Account) -> list[dict[str, Any]]:
    response = await client.get(f"{API}/notifications", headers=user.headers)
    assert response.status_code == 200, response.text
    return [item["refs"] for item in response.json()["items"]]


def _payload(**ids: uuid.UUID | None) -> dict[str, Any]:
    return {key: str(value) if value is not None else None for key, value in ids.items()}


# --- refs ---------------------------------------------------------------------------------


async def test_each_reference_kind_is_rendered(
    client: httpx.AsyncClient, session: AsyncSession, account: AccountFactory
) -> None:
    recipient = await account()
    anemone = await create_anemone_coronaria(session)
    badge = await create_badge(session, code="spil_kasifi")
    contest = await create_contest(session, slug="bahar-yarismasi", title="Bahar Yarışması")
    announcement = await _announcement(session, published_at=datetime.now(UTC))
    base = datetime.now(UTC) - timedelta(hours=1)
    await create_notification(
        session,
        user_id=recipient.id,
        kind=NotificationKind.OBSERVATION_VERIFIED,
        payload=_payload(observation_id=uuid.uuid4(), species_id=anemone.id),
        created_at=base,
    )
    await create_notification(
        session,
        user_id=recipient.id,
        kind=NotificationKind.BADGE_AWARDED,
        payload={**_payload(badge_id=badge.id, contest_id=None), "badge_code": badge.code},
        created_at=base + timedelta(minutes=1),
    )
    await create_notification(
        session,
        user_id=recipient.id,
        kind=NotificationKind.CONTEST_RESULT,
        payload={**_payload(contest_id=contest.id), "slug": contest.slug},
        created_at=base + timedelta(minutes=2),
    )
    await create_notification(
        session,
        user_id=recipient.id,
        kind=NotificationKind.ANNOUNCEMENT,
        payload=_payload(announcement_id=announcement.id),
        created_at=base + timedelta(minutes=3),
    )

    announcement_refs, contest_refs, badge_refs, species_refs = await _refs(client, recipient)

    assert species_refs == {
        "species": {
            "id": str(anemone.id),
            "scientific_name": "Anemone coronaria",
            "common_name_tr": "Anemon lalesi",
            "common_name_en": "Poppy anemone",
            "category_code": "flower",
            "is_endemic": True,
            "is_protected": False,
            "is_location_sensitive": True,
        },
        "badge": None,
        "contest": None,
        "announcement": None,
    }
    assert badge_refs["badge"] == {
        "id": str(badge.id),
        "code": "spil_kasifi",
        "name_tr": "Deneme Rozeti",
        "name_en": "Test Badge",
        "tier": "bronze",
        "icon_url": None,
        "is_active": True,
    }
    assert (badge_refs["species"], badge_refs["contest"]) == (None, None)
    assert contest_refs["contest"] == {"slug": "bahar-yarismasi", "title": "Bahar Yarışması"}
    assert announcement_refs["announcement"] == {
        "id": str(announcement.id),
        "title": "Spil Dağı bahar gezisi",
    }


async def test_references_to_gone_or_hidden_targets_are_null(
    client: httpx.AsyncClient, session: AsyncSession, account: AccountFactory
) -> None:
    recipient = await account()
    now = datetime.now(UTC)
    retired = await create_species(session, is_active=False)
    badge = await create_badge(session)
    draft = await create_contest(session, status=ContestStatus.DRAFT)
    removed_contest = await create_contest(session)
    unpublished = await _announcement(session, published_at=None)
    expired = await _announcement(
        session, published_at=now - timedelta(days=2), expires_at=now - timedelta(minutes=1)
    )
    removed_announcement = await _announcement(session, published_at=now)
    payloads = [
        _payload(species_id=retired.id),
        _payload(species_id=uuid.uuid4()),
        _payload(badge_id=badge.id),
        _payload(contest_id=draft.id),
        _payload(contest_id=removed_contest.id),
        _payload(announcement_id=unpublished.id),
        _payload(announcement_id=expired.id),
        _payload(announcement_id=removed_announcement.id),
        {"species_id": "not-a-uuid", "badge_id": 42},
    ]
    for payload in payloads:
        await create_notification(session, user_id=recipient.id, payload=payload)
    await session.execute(sa.delete(Badge).where(Badge.id == badge.id))
    await session.execute(sa.delete(Contest).where(Contest.id == removed_contest.id))
    await session.execute(sa.delete(Announcement).where(Announcement.id == removed_announcement.id))
    await session.commit()

    refs = await _refs(client, recipient)

    assert len(refs) == len(payloads)
    assert all(
        ref == {"species": None, "badge": None, "contest": None, "announcement": None}
        for ref in refs
    )


async def test_references_cost_one_query_per_kind_whatever_the_page_size(
    client: httpx.AsyncClient, session: AsyncSession, account: AccountFactory
) -> None:
    recipient = await account()
    announcement = await _announcement(session, published_at=datetime.now(UTC))
    for index in range(12):
        species = await create_species(session)
        badge = await create_badge(session)
        contest = await create_contest(session, slug=f"sayfa-yarismasi-{index}")
        await create_notification(
            session,
            user_id=recipient.id,
            kind=NotificationKind.BADGE_AWARDED,
            payload=_payload(
                species_id=species.id,
                badge_id=badge.id,
                contest_id=contest.id,
                announcement_id=announcement.id,
            ),
        )

    async def statements(limit: int) -> int:
        with counted_statements() as executed:
            response = await client.get(
                f"{API}/notifications", params={"limit": limit}, headers=recipient.headers
            )
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        assert len(items) == limit
        assert all(None not in item["refs"].values() for item in items)
        return len(executed)

    await statements(2)
    assert await statements(2) == await statements(12)


# --- Announcement broadcast ---------------------------------------------------------------


async def _publish(
    client: httpx.AsyncClient,
    moderator: Account,
    announcement_id: uuid.UUID,
    body: dict[str, Any] | None,
) -> httpx.Response:
    return await client.post(
        f"{API}/admin/announcements/{announcement_id}/publish",
        json=body,
        headers=moderator.headers,
    )


async def _broadcasts(session: AsyncSession) -> list[dict[str, Any]]:
    """The envelopes of the recorded ``announcement.published`` events, oldest first."""
    await session.commit()
    rows = (
        await session.scalars(
            sa.select(OutboxEvent)
            .where(OutboxEvent.event_type == ANNOUNCEMENT_EVENT)
            .order_by(OutboxEvent.id)
        )
    ).all()
    envelopes = [build_envelope(row) for row in rows]
    await session.commit()
    return envelopes


async def _announcement_notifications(session: AsyncSession, user: Account) -> list[Any]:
    return [
        row
        for row in await notifications_of(session, user.id)
        if row.kind is NotificationKind.ANNOUNCEMENT
    ]


@pytest.mark.parametrize("ordinary_users", [3, 4])
async def test_every_active_accepting_user_is_told_once_in_batches(
    client: httpx.AsyncClient,
    session: AsyncSession,
    account: AccountFactory,
    deps: NotificationDeps,
    ordinary_users: int,
) -> None:
    moderator = await account(role=UserRole.MODERATOR)
    told = [moderator, *[await account() for _ in range(ordinary_users)]]
    opted_out = await account()
    channel_off = await account()
    await set_user_settings(session, opted_out.id, notification_preferences={"announcement": False})
    await set_user_settings(
        session, channel_off.id, notification_preferences={"announcement": {"in_app": False}}
    )
    inactive = [
        await account(status=UserStatus.FROZEN),
        await account(status=UserStatus.BANNED),
    ]
    announcement = await _announcement(session, published_at=None)

    published = await _publish(client, moderator, announcement.id, {"notify": True})
    assert published.status_code == 200, published.text
    (delivery,) = await _broadcasts(session)
    assert delivery["payload"] == {"announcement_id": str(announcement.id)}

    with capture_module_logs(consumers) as logs:
        assert await handle(delivery, deps=deps) is HandlingOutcome.APPLIED

    for user in told:
        (row,) = await _announcement_notifications(session, user)
        assert row.payload == {"announcement_id": str(announcement.id)}
        assert row.dedupe_key == f"announcement:{announcement.id}"
    for user in [opted_out, channel_off, *inactive]:
        assert await _announcement_notifications(session, user) == []
    (summary,) = [entry for entry in logs if entry["event"] == "announcement_notifications_handled"]
    # Every active account is scanned (opted-out ones too); a full last batch
    # is followed by an empty one that claims the event.
    scanned = len(told) + 2
    assert summary["batches"] == scanned // BATCH_SIZE + 1
    assert summary["created"] == len(told)

    refs = await _refs(client, told[1])
    assert refs[0]["announcement"] == {"id": str(announcement.id), "title": announcement.title}


async def test_republishing_and_redelivery_never_notify_twice(
    client: httpx.AsyncClient,
    session: AsyncSession,
    account: AccountFactory,
    deps: NotificationDeps,
) -> None:
    moderator = await account(role=UserRole.MODERATOR)
    reader = await account()
    announcement = await _announcement(session, published_at=None)

    assert (await _publish(client, moderator, announcement.id, {"notify": True})).status_code == 200
    (first,) = await _broadcasts(session)
    assert await handle(first, deps=deps) is HandlingOutcome.APPLIED
    assert await handle(first, deps=deps) is HandlingOutcome.DUPLICATE

    unpublished = await client.post(
        f"{API}/admin/announcements/{announcement.id}/unpublish", headers=moderator.headers
    )
    assert unpublished.status_code == 200, unpublished.text
    assert (await _publish(client, moderator, announcement.id, {"notify": True})).status_code == 200
    _, second = await _broadcasts(session)
    assert await handle(second, deps=deps) is HandlingOutcome.SKIPPED

    for user in (moderator, reader):
        assert len(await _announcement_notifications(session, user)) == 1


async def test_notify_needs_an_announcement_visible_now(
    client: httpx.AsyncClient, session: AsyncSession, account: AccountFactory
) -> None:
    moderator = await account(role=UserRole.MODERATOR)
    now = datetime.now(UTC)
    scheduled = await _announcement(session, published_at=None)
    expired = await _announcement(
        session, published_at=now - timedelta(days=3), expires_at=now - timedelta(days=1)
    )

    future = await _publish(
        client,
        moderator,
        scheduled.id,
        {"published_at": (now + timedelta(days=1)).isoformat(), "notify": True},
    )
    past = (now - timedelta(days=3)).isoformat()
    stale = await _publish(client, moderator, expired.id, {"published_at": past, "notify": True})

    for response in (future, stale):
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "invalid_schedule"
    await session.refresh(scheduled)
    assert scheduled.published_at is None
    # Without notify both schedules are fine and record no broadcast.
    plain = await _publish(
        client, moderator, scheduled.id, {"published_at": (now + timedelta(days=1)).isoformat()}
    )
    assert plain.status_code == 200, plain.text
    archived = await _publish(client, moderator, expired.id, {"published_at": past})
    assert archived.status_code == 200, archived.text
    assert await _broadcasts(session) == []


async def test_an_announcement_withdrawn_before_delivery_notifies_nobody(
    client: httpx.AsyncClient,
    session: AsyncSession,
    account: AccountFactory,
    deps: NotificationDeps,
) -> None:
    moderator = await account(role=UserRole.MODERATOR)
    reader = await account()
    announcement = await _announcement(session, published_at=None)
    assert (await _publish(client, moderator, announcement.id, {"notify": True})).status_code == 200
    (delivery,) = await _broadcasts(session)
    unpublished = await client.post(
        f"{API}/admin/announcements/{announcement.id}/unpublish", headers=moderator.headers
    )
    assert unpublished.status_code == 200, unpublished.text

    assert await handle(delivery, deps=deps) is HandlingOutcome.SKIPPED
    assert await handle(delivery, deps=deps) is HandlingOutcome.DUPLICATE
    for user in (moderator, reader):
        assert await _announcement_notifications(session, user) == []
