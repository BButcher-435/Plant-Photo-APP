"""Announcements, contests and events (contract 16.6): the announcement
detail, the contest list's server time and the attributed event gallery."""

# Turkish names and places: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility, UserRole
from app.modules.contests.enums import AnnouncementKind, EventKind, EventStatus
from app.modules.contests.models import Announcement, CommunityEvent, EventMedia
from app.modules.settings.enums import ProfileVisibility
from tests.factories.contests import create_contest
from tests.factories.settings import set_user_settings
from tests.factories.social import block
from tests.factories.species import create_species
from tests.integration.api4.helpers import API, AccountFactory, counted_statements
from tests.integration.contests.helpers import observe


async def _announcement(
    session: AsyncSession,
    title: str,
    *,
    published_at: datetime | None,
    expires_at: datetime | None = None,
    body: str = "Toplanma saati 08.00.\nYanınıza su alın.",
) -> Announcement:
    item = Announcement(
        title=title,
        body=body,
        kind=AnnouncementKind.SYSTEM,
        published_at=published_at,
        expires_at=expires_at,
    )
    session.add(item)
    await session.commit()
    return item


async def _event(session: AsyncSession, slug: str) -> CommunityEvent:
    now = datetime.now(UTC)
    event = CommunityEvent(
        slug=slug,
        title=f"Etkinlik {slug}",
        kind=EventKind.FIELD_TRIP,
        status=EventStatus.COMPLETED,
        starts_at=now - timedelta(days=2),
        ends_at=now - timedelta(days=2) + timedelta(hours=3),
    )
    session.add(event)
    await session.commit()
    return event


async def _gallery(session: AsyncSession, event_id: uuid.UUID, media_ids: list[uuid.UUID]) -> None:
    session.add_all(
        EventMedia(event_id=event_id, media_id=media_id, position=position)
        for position, media_id in enumerate(media_ids, start=1)
    )
    await session.commit()


async def test_a_live_announcement_has_a_detail_and_others_are_not_found(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    now = datetime.now(UTC)
    live = await _announcement(session, "Spil gezisi", published_at=now - timedelta(hours=1))
    hidden = [
        await _announcement(session, "taslak", published_at=None),
        await _announcement(session, "planli", published_at=now + timedelta(hours=1)),
        await _announcement(
            session,
            "suresi dolan",
            published_at=now - timedelta(days=2),
            expires_at=now - timedelta(minutes=1),
        ),
    ]

    detail = await client.get(f"{API}/announcements/{live.id}")
    listing = await client.get(f"{API}/announcements")

    assert detail.status_code == 200, detail.text
    assert detail.json() == listing.json()["items"][0]
    assert detail.json()["body"] == "Toplanma saati 08.00.\nYanınıza su alın."
    for announcement_id in [item.id for item in hidden] + [uuid.uuid4()]:
        response = await client.get(f"{API}/announcements/{announcement_id}")
        assert response.status_code == 404, response.text
        assert response.json()["code"] == "announcement_not_found"


async def test_announcement_bodies_are_stored_as_plain_text(
    client: httpx.AsyncClient, account: AccountFactory
) -> None:
    moderator = await account(role=UserRole.MODERATOR)
    body = "**Kalın değil**\n<b>etiket değil</b>\n[bağlantı](https://example.org)"

    created = await client.post(
        f"{API}/admin/announcements",
        json={"title": "Biçimsiz metin", "body": body, "kind": "system"},
        headers=moderator.headers,
    )
    assert created.status_code == 201, created.text
    published = await client.post(
        f"{API}/admin/announcements/{created.json()['id']}/publish", headers=moderator.headers
    )
    assert published.status_code == 200, published.text

    detail = await client.get(f"{API}/announcements/{created.json()['id']}")
    assert detail.json()["body"] == body


async def test_the_contest_list_carries_the_server_time(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await create_contest(session, slug="zamanli-yarisma")
    before = datetime.now(UTC)

    response = await client.get(f"{API}/contests")

    after = datetime.now(UTC)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"items", "next_cursor", "server_time"}
    assert [item["slug"] for item in body["items"]] == ["zamanli-yarisma"]
    assert before <= datetime.fromisoformat(body["server_time"]) <= after
    empty = await client.get(f"{API}/contests", params={"status": "past"})
    assert empty.json()["items"] == []
    assert "server_time" in empty.json()


async def test_gallery_photos_credit_their_observation_and_viewable_observer(
    client: httpx.AsyncClient, session: AsyncSession, account: AccountFactory
) -> None:
    viewer = await account()
    shown = await account(display_name="Ayşe Doğa")
    private_profile = await account()
    blocker = await account()
    await set_user_settings(
        session, private_profile.id, profile_visibility=ProfileVisibility.PRIVATE
    )
    await block(session, blocker.id, viewer.id)
    species = await create_species(session)
    by_shown = await observe(session, shown.id, species.id)
    by_private_profile = await observe(session, private_profile.id, species.id, hours=1)
    by_blocker = await observe(session, blocker.id, species.id, hours=2)
    followers_only = await observe(
        session, shown.id, species.id, hours=3, visibility=ContentVisibility.FOLLOWERS
    )
    event = await _event(session, "spil-galeri")
    await _gallery(
        session,
        event.id,
        [
            by_shown.media_id,
            by_private_profile.media_id,
            by_blocker.media_id,
            followers_only.media_id,
        ],
    )

    # Positions follow the list above; galleries show public observation photos only.
    async def gallery(headers: dict[str, str] | None = None) -> dict[int, dict[str, Any]]:
        response = await client.get(f"{API}/events/spil-galeri", headers=headers or {})
        assert response.status_code == 200, response.text
        return {item["position"]: item for item in response.json()["gallery"]}

    anonymous = await gallery()
    assert sorted(anonymous) == [1, 2, 3]
    assert anonymous[1]["observation_id"] == str(by_shown.id)
    assert anonymous[1]["observer"] == {
        "id": str(shown.id),
        "username": anonymous[1]["observer"]["username"],
        "display_name": "Ayşe Doğa",
        "avatar_url": None,
    }
    assert anonymous[2]["observation_id"] == str(by_private_profile.id)
    assert anonymous[2]["observer"] is None
    assert anonymous[3]["observation_id"] == str(by_blocker.id)
    assert anonymous[3]["observer"]["id"] == str(blocker.id)

    seen_by_viewer = await gallery(viewer.headers)
    assert seen_by_viewer[3]["observation_id"] == str(by_blocker.id)
    assert seen_by_viewer[3]["observer"] is None
    assert seen_by_viewer[1]["observer"]["id"] == str(shown.id)


async def test_the_gallery_attribution_is_one_batched_lookup(
    client: httpx.AsyncClient, session: AsyncSession, account: AccountFactory
) -> None:
    observers = [await account() for _ in range(4)]
    species = await create_species(session)
    photos = [
        (await observe(session, observer.id, species.id, hours=index)).media_id
        for index, observer in enumerate(observers)
    ]
    small = await _event(session, "kucuk-galeri")
    large = await _event(session, "buyuk-galeri")
    await _gallery(session, small.id, photos[:1])
    await _gallery(session, large.id, photos)

    async def statements(slug: str, photo_count: int) -> int:
        with counted_statements() as executed:
            response = await client.get(f"{API}/events/{slug}")
        assert response.status_code == 200, response.text
        assert len(response.json()["gallery"]) == photo_count
        return len(executed)

    await statements("kucuk-galeri", 1)
    assert await statements("kucuk-galeri", 1) == await statements("buyuk-galeri", len(photos))
