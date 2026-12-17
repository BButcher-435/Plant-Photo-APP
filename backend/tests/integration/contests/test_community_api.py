"""Announcements and community events: listings, gallery and winners rendered per viewer."""

# Turkish names and places: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings, Settings
from app.core.enums import ContentVisibility
from app.core.geo import SRID_WGS84
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.contests.enums import AnnouncementKind, ContestStatus, EventKind, EventStatus
from app.modules.contests.models import Announcement, CommunityEvent, EventMedia
from tests.factories.auth import auth_headers, create_user
from tests.factories.contests import create_contest
from tests.factories.settings import set_user_settings
from tests.factories.social import block
from tests.factories.species import create_species
from tests.integration.contests.helpers import observe, soft_delete

API = "/api/v1"


async def _announcement(
    session: AsyncSession,
    title: str,
    *,
    published_at: datetime | None,
    pinned: bool = False,
    expires_at: datetime | None = None,
    contest_id: uuid.UUID | None = None,
    event_id: uuid.UUID | None = None,
) -> Announcement:
    item = Announcement(
        title=title,
        body="Ayrıntılar duyuruda.",
        kind=AnnouncementKind.SYSTEM,
        is_pinned=pinned,
        published_at=published_at,
        expires_at=expires_at,
        contest_id=contest_id,
        event_id=event_id,
    )
    session.add(item)
    await session.commit()
    return item


async def _event(
    session: AsyncSession,
    slug: str,
    *,
    status: EventStatus = EventStatus.PUBLISHED,
    starts_in: timedelta = timedelta(days=2),
    hours: float = 3,
    **values: Any,
) -> CommunityEvent:
    now = datetime.now(UTC)
    event = CommunityEvent(
        slug=slug,
        title=f"Etkinlik {slug}",
        kind=EventKind.FIELD_TRIP,
        status=status,
        starts_at=now + starts_in,
        ends_at=now + starts_in + timedelta(hours=hours),
        **values,
    )
    session.add(event)
    await session.commit()
    return event


def _titles(response: httpx.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["title"] for item in response.json()["items"]]


async def test_announcements_are_published_unexpired_and_pinned_first(
    session: AsyncSession, client: httpx.AsyncClient
) -> None:
    now = datetime.now(UTC)
    await _announcement(session, "old", published_at=now - timedelta(days=3))
    await _announcement(session, "new", published_at=now - timedelta(hours=1))
    await _announcement(session, "pinned", published_at=now - timedelta(days=9), pinned=True)
    await _announcement(session, "draft", published_at=None)
    await _announcement(session, "scheduled", published_at=now + timedelta(hours=1))
    await _announcement(
        session,
        "expired",
        published_at=now - timedelta(days=2),
        expires_at=now - timedelta(minutes=1),
    )
    await _announcement(
        session,
        "expiring",
        published_at=now - timedelta(days=4),
        expires_at=now + timedelta(days=1),
    )

    first = await client.get(f"{API}/announcements", params={"limit": 2})
    rest = await client.get(
        f"{API}/announcements", params={"limit": 2, "cursor": first.json()["next_cursor"]}
    )

    assert _titles(first) + _titles(rest) == ["pinned", "new", "old", "expiring"]
    assert rest.json()["next_cursor"] is None


async def test_announcements_name_their_public_contest_and_event(
    session: AsyncSession, client: httpx.AsyncClient
) -> None:
    now = datetime.now(UTC)
    public_contest = await create_contest(session, slug="duyuru-yarisma", title="Kayaç Avı")
    draft_contest = await create_contest(session, status=ContestStatus.DRAFT)
    event = await _event(session, "duyuru-etkinlik")
    draft_event = await _event(session, "taslak-etkinlik", status=EventStatus.DRAFT)
    await _announcement(
        session,
        "linked",
        published_at=now - timedelta(hours=2),
        contest_id=public_contest.id,
        event_id=event.id,
    )
    await _announcement(
        session,
        "hidden links",
        published_at=now - timedelta(hours=3),
        contest_id=draft_contest.id,
        event_id=draft_event.id,
    )

    items = (await client.get(f"{API}/announcements")).json()["items"]

    assert items[0]["contest"] == {
        "id": str(public_contest.id),
        "slug": "duyuru-yarisma",
        "title": "Kayaç Avı",
        "status": "active",
    }
    assert items[0]["event"] == {
        "id": str(event.id),
        "slug": "duyuru-etkinlik",
        "title": "Etkinlik duyuru-etkinlik",
    }
    assert items[1]["contest"] is None
    assert items[1]["event"] is None


async def test_events_are_split_into_upcoming_and_past(
    session: AsyncSession, client: httpx.AsyncClient
) -> None:
    await _event(session, "soon", starts_in=timedelta(days=1))
    await _event(session, "later", starts_in=timedelta(days=5))
    await _event(session, "running-now", starts_in=timedelta(hours=-1))
    await _event(session, "ended", starts_in=timedelta(days=-3))
    await _event(session, "completed", status=EventStatus.COMPLETED, starts_in=timedelta(days=-9))
    await _event(session, "draft", status=EventStatus.DRAFT)
    await _event(session, "cancelled", status=EventStatus.CANCELLED)

    upcoming = await client.get(f"{API}/events")
    past = await client.get(f"{API}/events", params={"when": "past"})

    assert [item["slug"] for item in upcoming.json()["items"]] == ["running-now", "soon", "later"]
    assert [item["slug"] for item in past.json()["items"]] == ["ended", "completed"]
    for slug in ("draft", "cancelled"):
        response = await client.get(f"{API}/events/{slug}")
        assert response.status_code == 404
        assert response.json()["code"] == "event_not_found"


async def test_event_details_show_the_public_gallery_in_order(
    session: AsyncSession, client: httpx.AsyncClient, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    first = await observe(session, observer.id, species.id)
    second = await observe(session, observer.id, species.id, hours=1)
    gone = await observe(session, observer.id, species.id, hours=2)
    private = await observe(
        session, observer.id, species.id, hours=3, visibility=ContentVisibility.PRIVATE
    )
    event = await _event(
        session,
        "spil-gezisi",
        status=EventStatus.COMPLETED,
        starts_in=timedelta(days=-2),
        location_name="Spil Dağı Milli Parkı",
        location=f"SRID={SRID_WGS84};POINT(27.40 38.55)",
        cover_media_id=second.media_id,
    )
    for position, photo, caption in (
        (2, first.media_id, "Sabah"),
        (1, second.media_id, None),
        (3, gone.media_id, "Silinen"),
        (4, private.media_id, "Gizli"),
    ):
        session.add(
            EventMedia(event_id=event.id, media_id=photo, position=position, caption=caption)
        )
    await session.commit()
    await soft_delete(session, gone)

    response = await client.get(f"{API}/events/spil-gezisi")

    body = response.json()
    assert response.status_code == 200
    assert [item["caption"] for item in body["gallery"]] == [None, "Sabah"]
    assert [item["position"] for item in body["gallery"]] == [1, 2]
    for item in body["gallery"]:
        assert item["media"]["thumb_url"] is not None
        assert "/derived/" in item["media"]["display_url"]
        assert "X-Amz" not in item["media"]["display_url"]
    assert body["cover_url"] is not None
    assert body["meeting_point"] == {"latitude": 38.55, "longitude": 27.4}
    assert body["location_name"] == "Spil Dağı Milli Parkı"
    assert body["winners_summary"] is None

    await soft_delete(session, second)
    after = (await client.get(f"{API}/events/spil-gezisi")).json()

    assert after["cover_url"] is None
    assert [item["caption"] for item in after["gallery"]] == ["Sabah"]


async def test_winners_are_rendered_for_each_viewer(
    session: AsyncSession,
    client: httpx.AsyncClient,
    api_settings: Settings,
    fast_security: SecuritySettings,
) -> None:
    now = datetime.now(UTC)
    shown = await create_user(session, settings=fast_security, display_name="Ayşe Doğa")
    hiding = await create_user(session, settings=fast_security)
    frozen = await create_user(session, settings=fast_security)
    blocking = await create_user(session, settings=fast_security)
    viewer = await create_user(session, settings=fast_security)
    await set_user_settings(session, hiding.id, show_in_leaderboards=False)
    await session.execute(
        sa.update(User).where(User.id == frozen.id).values(status=UserStatus.FROZEN)
    )
    await session.commit()
    await block(session, blocking.id, viewer.id)
    finished = await create_contest(
        session, slug="odul-yarisma", status=ContestStatus.FINISHED, finalized_at=now
    )
    winners = [
        {"rank": rank, "user_id": str(member.id), "score": score}
        for rank, member, score in (
            (1, shown, 5.0),
            (2, hiding, 4.0),
            (3, frozen, 3.0),
            (4, blocking, 2.0),
        )
    ]
    await _event(
        session,
        "odul-toreni",
        status=EventStatus.COMPLETED,
        starts_in=timedelta(days=-1),
        contest_id=finished.id,
        winners_summary={
            "contest_id": str(finished.id),
            "finalized_at": now.isoformat(),
            "winners": winners,
        },
    )

    as_viewer = await client.get(
        f"{API}/events/odul-toreni", headers=auth_headers(api_settings, viewer)
    )
    anonymous = await client.get(f"{API}/events/odul-toreni")

    summary = as_viewer.json()["winners_summary"]
    assert summary["contest_id"] == str(finished.id)
    assert datetime.fromisoformat(summary["finalized_at"]) == now
    assert [(item["rank"], item["score"]) for item in summary["winners"]] == [
        (1, 5.0),
        (2, 4.0),
        (3, 3.0),
        (4, 2.0),
    ]
    users = [item["user"] for item in summary["winners"]]
    assert users[0] == {
        "id": str(shown.id),
        "username": users[0]["username"],
        "display_name": "Ayşe Doğa",
        "avatar_url": None,
    }
    assert users[1:] == [None, None, None]
    for hidden in (hiding, frozen, blocking):
        assert str(hidden.id) not in as_viewer.text
    # The block hides the winner only from the users involved.
    anonymous_users = [item["user"] for item in anonymous.json()["winners_summary"]["winners"]]
    assert anonymous_users[3]["id"] == str(blocking.id)
    assert anonymous_users[1] is None
    assert anonymous.json()["contest"]["slug"] == "odul-yarisma"


async def test_a_malformed_summary_renders_as_none(
    session: AsyncSession, client: httpx.AsyncClient
) -> None:
    await _event(session, "bozuk-ozet", winners_summary={"winners": "nope"})

    response = await client.get(f"{API}/events/bozuk-ozet")

    assert response.status_code == 200
    assert response.json()["winners_summary"] is None
