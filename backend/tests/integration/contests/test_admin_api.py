"""Moderator endpoints: permissions, validation and transitions of contests,
announcements and community events."""

# Turkish names and places: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001, RUF003

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings, Settings
from app.core.enums import ContentVisibility, UserRole
from app.modules.auth.models import User
from app.modules.contests.enums import ContestStatus
from app.modules.contests.models import Announcement, EventMedia
from app.modules.observations.enums import ObservationStatus
from tests.factories.auth import auth_headers, create_user
from tests.factories.badges import create_badge
from tests.factories.contests import add_participant, create_contest
from tests.factories.species import create_species
from tests.integration.contests.helpers import observe, soft_delete

API = "/api/v1"
NOW = datetime.now(UTC)
# ~ 52 km x 39 km around Spil Dağı (about 2,000 km²).
MANISA = [[27.2, 38.45], [27.8, 38.45], [27.8, 38.8], [27.2, 38.8], [27.2, 38.45]]


def _polygon(ring: list[list[float]] = MANISA) -> dict[str, Any]:
    return {"type": "Polygon", "coordinates": [ring]}


def _contest_body(slug: str = "manisa-flora-week", **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "slug": slug,
        "title": "Manisa Endemic Flora Week",
        "description": "Spil Dağı çevresinde endemik bitkiler.",
        "scoring_rule": "unique_species",
        "starts_at": (NOW + timedelta(days=10)).isoformat(),
        "ends_at": (NOW + timedelta(days=17)).isoformat(),
        "categories": ["flower", "plant", "flower"],
        "region_name": "Manisa",
        "region": _polygon(),
        "endemic_only": True,
        "max_entries_per_user": 20,
    }
    body.update(overrides)
    return body


@pytest.fixture
async def moderator(session: AsyncSession, fast_security: SecuritySettings) -> User:
    return await create_user(session, settings=fast_security, role=UserRole.MODERATOR)


@pytest.fixture
def headers(api_settings: Settings, moderator: User) -> dict[str, str]:
    return auth_headers(api_settings, moderator)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/admin/contests"),
        ("POST", "/admin/contests"),
        ("POST", f"/admin/contests/{uuid.UUID(int=1)}/publish"),
        ("GET", "/admin/announcements"),
        ("POST", "/admin/announcements"),
        ("DELETE", f"/admin/announcements/{uuid.UUID(int=1)}"),
        ("GET", "/admin/events"),
        ("POST", f"/admin/events/{uuid.UUID(int=1)}/gallery"),
    ],
)
async def test_moderator_permissions_are_required(
    session: AsyncSession,
    client: httpx.AsyncClient,
    api_settings: Settings,
    fast_security: SecuritySettings,
    *,
    method: str,
    path: str,
) -> None:
    member = await create_user(session, settings=fast_security)
    expert = await create_user(session, settings=fast_security, role=UserRole.EXPERT)

    anonymous = await client.request(method, f"{API}{path}", json={})
    as_member = await client.request(
        method, f"{API}{path}", json={}, headers=auth_headers(api_settings, member)
    )
    as_expert = await client.request(
        method, f"{API}{path}", json={}, headers=auth_headers(api_settings, expert)
    )

    assert anonymous.status_code == 401
    assert as_member.status_code == as_expert.status_code == 403
    assert as_member.json()["code"] == "permission_denied"


async def test_creating_a_contest_stores_a_draft_with_its_region(
    session: AsyncSession,
    client: httpx.AsyncClient,
    headers: dict[str, str],
    moderator: User,
    fast_security: SecuritySettings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    photo = await observe(session, observer.id, species.id)
    prize = await create_badge(session, rule_type="contest_prize", rule_params={})

    response = await client.post(
        f"{API}/admin/contests",
        json=_contest_body(prize_badge_id=str(prize.id), cover_observation_id=str(photo.id)),
        headers=headers,
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "draft"
    assert body["categories"] == ["flower", "plant"]
    assert body["region"] == {"type": "MultiPolygon", "coordinates": [[MANISA]]}
    assert body["prize_badge_id"] == str(prize.id)
    assert body["cover_media_id"] == str(photo.media_id)
    assert body["cover_url"] is not None
    assert body["participant_count"] == 0
    listed = await client.get(f"{API}/admin/contests", headers=headers)
    assert [item["slug"] for item in listed.json()["items"]] == ["manisa-flora-week"]
    detail = await client.get(f"{API}/admin/contests/{body['id']}", headers=headers)
    assert detail.json() == body
    # Drafts stay invisible to everyone else.
    assert (await client.get(f"{API}/contests/manisa-flora-week")).status_code == 404
    assert moderator.id


async def test_slugs_are_validated_and_unique(
    session: AsyncSession, client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    await create_contest(session, slug="taken-slug")

    taken = await client.post(
        f"{API}/admin/contests", json=_contest_body("taken-slug"), headers=headers
    )
    malformed = await client.post(
        f"{API}/admin/contests", json=_contest_body("Not A Slug"), headers=headers
    )
    short = await client.post(f"{API}/admin/contests", json=_contest_body("ab"), headers=headers)

    assert taken.status_code == 409
    assert taken.json()["code"] == "slug_taken"
    assert malformed.status_code == short.status_code == 422


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"ends_at": (NOW + timedelta(days=10)).isoformat()}, "invalid_schedule"),
        ({"categories": ["flower", "dragons"]}, "unknown_category"),
        ({"prize_badge_id": str(uuid.UUID(int=7))}, "unknown_badge"),
        ({"cover_observation_id": str(uuid.UUID(int=7))}, "observation_not_eligible"),
    ],
)
async def test_contest_fields_are_checked(
    client: httpx.AsyncClient, headers: dict[str, str], overrides: dict[str, Any], code: str
) -> None:
    response = await client.post(
        f"{API}/admin/contests", json=_contest_body(**overrides), headers=headers
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == code


BOW_TIE = [[27.2, 38.45], [27.8, 38.8], [27.8, 38.45], [27.2, 38.8], [27.2, 38.45]]
# ~ 1 km x 1 km: smaller than one resolution-6 cell.
TINY = [[27.40, 38.60], [27.41, 38.60], [27.41, 38.61], [27.40, 38.61], [27.40, 38.60]]
# Most of Anatolia: above the 200,000 km² default.
HUGE = [[26.0, 36.0], [44.0, 36.0], [44.0, 42.0], [26.0, 42.0], [26.0, 36.0]]


@pytest.mark.parametrize(
    "region",
    [
        _polygon([[27.2, 38.45], [27.8, 95.0], [27.8, 38.8], [27.2, 38.45]]),
        _polygon([[-181.0, 38.45], [27.8, 38.45], [27.8, 38.8], [-181.0, 38.45]]),
        _polygon(BOW_TIE),
        _polygon(TINY),
        _polygon(HUGE),
        _polygon(MANISA[:4]),
        {"type": "Point", "coordinates": [27.4, 38.6]},
        {"type": "Polygon", "coordinates": "MANISA"},
    ],
    ids=[
        "latitude",
        "longitude",
        "self-intersecting",
        "too-small",
        "too-large",
        "open",
        "point",
        "text",
    ],
)
async def test_regions_must_be_valid_polygons_within_the_bounds(
    client: httpx.AsyncClient, headers: dict[str, str], region: dict[str, Any]
) -> None:
    response = await client.post(
        f"{API}/admin/contests", json=_contest_body(region=region), headers=headers
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_region"
    assert "95" not in response.json()["detail"]


async def test_the_vertex_limit_follows_the_settings(
    client: httpx.AsyncClient, headers: dict[str, str], api_settings: Settings
) -> None:
    limit = api_settings.contests.region_max_vertices
    # A valid ring (a fine-grained square edge) with one vertex too many.
    edge = [[27.2 + 0.6 * index / limit, 38.45] for index in range(limit - 3)]
    ring = [*edge, [27.8, 38.45], [27.8, 38.8], [27.2, 38.8], [27.2, 38.45]]
    assert len(ring) == limit + 1

    too_many = await client.post(
        f"{API}/admin/contests", json=_contest_body(region=_polygon(ring)), headers=headers
    )
    allowed = await client.post(
        f"{API}/admin/contests",
        json=_contest_body("vertex-limit", region=_polygon([ring[0], *ring[2:]])),
        headers=headers,
    )

    assert too_many.status_code == 422
    assert too_many.json()["code"] == "invalid_region"
    assert f"more than {limit} vertices" in too_many.json()["detail"]
    assert allowed.status_code == 201, allowed.text


async def test_covers_need_a_verified_public_live_observation(
    session: AsyncSession,
    client: httpx.AsyncClient,
    headers: dict[str, str],
    fast_security: SecuritySettings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    pending = await observe(session, observer.id, species.id, status=ObservationStatus.PENDING)
    private = await observe(session, observer.id, species.id, visibility=ContentVisibility.PRIVATE)
    deleted = await observe(session, observer.id, species.id, deleted=True)

    for observation in (pending, private, deleted):
        response = await client.post(
            f"{API}/admin/contests",
            json=_contest_body(
                f"cover-{observation.id.hex[:8]}", cover_observation_id=str(observation.id)
            ),
            headers=headers,
        )
        assert response.status_code == 422
        assert response.json()["code"] == "observation_not_eligible"


async def test_drafts_can_be_changed_freely(
    session: AsyncSession, client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    created = await client.post(f"{API}/admin/contests", json=_contest_body(), headers=headers)
    contest_id = created.json()["id"]

    response = await client.patch(
        f"{API}/admin/contests/{contest_id}",
        json={
            "title": "Kayaç ve Mineral Avı",
            "scoring_rule": "verified_count",
            "categories": ["rock"],
            "region": None,
            "max_entries_per_user": None,
            "starts_at": (NOW - timedelta(days=1)).isoformat(),
        },
        headers=headers,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "Kayaç ve Mineral Avı"
    assert body["scoring_rule"] == "verified_count"
    assert body["categories"] == ["rock"]
    assert body["region"] is None
    assert body["max_entries_per_user"] is None
    assert body["description"] == "Spil Dağı çevresinde endemik bitkiler."
    null_title = await client.patch(
        f"{API}/admin/contests/{contest_id}", json={"title": None}, headers=headers
    )
    assert null_title.status_code == 422
    # Categories overlapping the current ones (same keys removed and re-added).
    overlapping = await client.patch(
        f"{API}/admin/contests/{contest_id}",
        json={"categories": ["rock", "mountain", "rock"]},
        headers=headers,
    )
    assert overlapping.status_code == 200, overlapping.text
    assert overlapping.json()["categories"] == ["mountain", "rock"]
    cleared = await client.patch(
        f"{API}/admin/contests/{contest_id}", json={"categories": []}, headers=headers
    )
    assert cleared.json()["categories"] == []


async def test_the_rules_freeze_once_observations_could_enter(
    session: AsyncSession, client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    future = await create_contest(
        session,
        status=ContestStatus.SCHEDULED,
        starts_at=NOW + timedelta(days=3),
        ends_at=NOW + timedelta(days=9),
    )
    started = await create_contest(
        session, status=ContestStatus.SCHEDULED, starts_at=NOW - timedelta(minutes=1)
    )
    active = await create_contest(session, status=ContestStatus.ACTIVE)

    future_rules = await client.patch(
        f"{API}/admin/contests/{future.id}", json={"categories": ["tree"]}, headers=headers
    )
    into_the_past = await client.patch(
        f"{API}/admin/contests/{future.id}",
        json={"starts_at": (NOW - timedelta(hours=1)).isoformat()},
        headers=headers,
    )
    started_title = await client.patch(
        f"{API}/admin/contests/{started.id}", json={"title": "Yeni başlık"}, headers=headers
    )
    started_rules = await client.patch(
        f"{API}/admin/contests/{started.id}", json={"endemic_only": True}, headers=headers
    )
    active_title = await client.patch(
        f"{API}/admin/contests/{active.id}", json={"title": "Yeni başlık"}, headers=headers
    )

    assert future_rules.status_code == 200
    assert future_rules.json()["categories"] == ["tree"]
    assert into_the_past.status_code == 409
    assert into_the_past.json()["code"] == "contest_locked"
    assert started_title.status_code == 200
    assert started_rules.status_code == 409
    assert started_rules.json()["code"] == "contest_locked"
    assert active_title.status_code == 409
    assert active_title.json()["code"] == "contest_locked"


async def test_publishing_and_archiving(
    session: AsyncSession, client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    created = await client.post(f"{API}/admin/contests", json=_contest_body(), headers=headers)
    contest_id = created.json()["id"]
    ended_draft = await create_contest(
        session,
        status=ContestStatus.DRAFT,
        starts_at=NOW - timedelta(days=9),
        ends_at=NOW - timedelta(days=1),
    )
    active = await create_contest(session, status=ContestStatus.ACTIVE)
    finalized = await create_contest(session, status=ContestStatus.FINISHED, finalized_at=NOW)
    unfinalized = await create_contest(session, status=ContestStatus.FINISHED)

    published = await client.post(f"{API}/admin/contests/{contest_id}/publish", headers=headers)
    again = await client.post(f"{API}/admin/contests/{contest_id}/publish", headers=headers)
    already_ended = await client.post(
        f"{API}/admin/contests/{ended_draft.id}/publish", headers=headers
    )
    not_draft = await client.post(f"{API}/admin/contests/{active.id}/publish", headers=headers)
    archived = await client.post(f"{API}/admin/contests/{finalized.id}/archive", headers=headers)
    archived_again = await client.post(
        f"{API}/admin/contests/{finalized.id}/archive", headers=headers
    )
    not_final = await client.post(f"{API}/admin/contests/{unfinalized.id}/archive", headers=headers)
    unknown = await client.post(f"{API}/admin/contests/{uuid.uuid4()}/archive", headers=headers)

    assert published.json()["status"] == again.json()["status"] == "scheduled"
    assert (await client.get(f"{API}/contests/manisa-flora-week")).status_code == 200
    assert already_ended.status_code == 422
    assert already_ended.json()["code"] == "invalid_schedule"
    assert not_draft.status_code == 409
    assert not_draft.json()["code"] == "contest_not_draft"
    assert archived.json()["status"] == archived_again.json()["status"] == "archived"
    assert not_final.status_code == 409
    assert not_final.json()["code"] == "contest_not_finalized"
    assert unknown.status_code == 404


async def test_announcements_lifecycle(
    session: AsyncSession, client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    linked = await create_contest(session, slug="announced-contest")
    created = await client.post(
        f"{API}/admin/announcements",
        json={
            "title": "Bakım çalışması",
            "body": "Cumartesi gecesi kısa bir kesinti olacak.",
            "kind": "maintenance",
            "contest_id": str(linked.id),
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    announcement_id = created.json()["id"]
    assert created.json()["published_at"] is None
    assert (await client.get(f"{API}/announcements")).json()["items"] == []

    published = await client.post(
        f"{API}/admin/announcements/{announcement_id}/publish", headers=headers
    )
    assert published.status_code == 200
    assert published.json()["published_at"] is not None
    assert [item["id"] for item in (await client.get(f"{API}/announcements")).json()["items"]] == [
        announcement_id
    ]

    scheduled_at = NOW + timedelta(days=1)
    scheduled = await client.post(
        f"{API}/admin/announcements/{announcement_id}/publish",
        json={"published_at": scheduled_at.isoformat()},
        headers=headers,
    )
    assert datetime.fromisoformat(scheduled.json()["published_at"]) == scheduled_at
    assert (await client.get(f"{API}/announcements")).json()["items"] == []

    bad_expiry = await client.patch(
        f"{API}/admin/announcements/{announcement_id}",
        json={"expires_at": NOW.isoformat()},
        headers=headers,
    )
    assert bad_expiry.status_code == 422
    assert bad_expiry.json()["code"] == "invalid_schedule"

    updated = await client.patch(
        f"{API}/admin/announcements/{announcement_id}",
        json={"is_pinned": True, "contest_id": None},
        headers=headers,
    )
    assert updated.json()["is_pinned"] is True
    assert updated.json()["contest_id"] is None
    unpublished = await client.post(
        f"{API}/admin/announcements/{announcement_id}/unpublish", headers=headers
    )
    assert unpublished.json()["published_at"] is None
    listed = await client.get(f"{API}/admin/announcements", headers=headers)
    assert [item["id"] for item in listed.json()["items"]] == [announcement_id]

    deleted = await client.delete(f"{API}/admin/announcements/{announcement_id}", headers=headers)
    gone = await client.delete(f"{API}/admin/announcements/{announcement_id}", headers=headers)
    assert deleted.status_code == 204
    assert gone.status_code == 404
    assert gone.json()["code"] == "announcement_not_found"
    await session.commit()
    assert not (await session.scalars(sa.select(Announcement))).all()


async def test_announcement_links_must_exist(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    body = {"title": "Duyuru", "body": "Metin", "kind": "system"}

    contest = await client.post(
        f"{API}/admin/announcements",
        json={**body, "contest_id": str(uuid.uuid4())},
        headers=headers,
    )
    event = await client.post(
        f"{API}/admin/announcements", json={**body, "event_id": str(uuid.uuid4())}, headers=headers
    )

    assert contest.json()["code"] == "unknown_contest"
    assert event.json()["code"] == "unknown_event"


def _event_body(slug: str = "spil-gezisi", **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "slug": slug,
        "title": "Spil Dağı doğa yürüyüşü",
        "kind": "field_trip",
        "starts_at": (NOW + timedelta(days=5)).isoformat(),
        "ends_at": (NOW + timedelta(days=5, hours=4)).isoformat(),
        "location_name": "Spil Dağı Milli Parkı",
        "meeting_point": {"latitude": 38.55, "longitude": 27.4},
    }
    body.update(overrides)
    return body


async def test_events_lifecycle_and_transitions(
    session: AsyncSession, client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    created = await client.post(f"{API}/admin/events", json=_event_body(), headers=headers)
    assert created.status_code == 201, created.text
    event_id = created.json()["id"]
    assert created.json()["status"] == "draft"
    assert created.json()["meeting_point"] == {"latitude": 38.55, "longitude": 27.4}
    taken = await client.post(f"{API}/admin/events", json=_event_body(), headers=headers)
    assert taken.status_code == 409
    assert taken.json()["code"] == "slug_taken"
    backwards = await client.post(
        f"{API}/admin/events",
        json=_event_body("backwards", ends_at=(NOW + timedelta(days=4)).isoformat()),
        headers=headers,
    )
    assert backwards.json()["code"] == "invalid_schedule"

    complete_draft = await client.post(f"{API}/admin/events/{event_id}/complete", headers=headers)
    published = await client.post(f"{API}/admin/events/{event_id}/publish", headers=headers)
    published_again = await client.post(f"{API}/admin/events/{event_id}/publish", headers=headers)
    completed = await client.post(f"{API}/admin/events/{event_id}/complete", headers=headers)
    cancel_completed = await client.post(f"{API}/admin/events/{event_id}/cancel", headers=headers)
    republish = await client.post(f"{API}/admin/events/{event_id}/publish", headers=headers)

    assert complete_draft.status_code == 409
    assert complete_draft.json()["code"] == "event_status_conflict"
    assert published.json()["status"] == published_again.json()["status"] == "published"
    assert completed.json()["status"] == "completed"
    assert cancel_completed.status_code == republish.status_code == 409

    other = await client.post(f"{API}/admin/events", json=_event_body("iptal"), headers=headers)
    cancelled = await client.post(
        f"{API}/admin/events/{other.json()['id']}/cancel", headers=headers
    )
    assert cancelled.json()["status"] == "cancelled"
    assert (await client.get(f"{API}/events/iptal")).status_code == 404
    listed = await client.get(f"{API}/admin/events", headers=headers)
    assert {item["slug"] for item in listed.json()["items"]} == {"spil-gezisi", "iptal"}

    moved = await client.patch(
        f"{API}/admin/events/{event_id}",
        json={"meeting_point": None, "title": "Yeni rota"},
        headers=headers,
    )
    assert moved.json()["meeting_point"] is None
    assert moved.json()["title"] == "Yeni rota"


async def test_linking_a_finalised_contest_copies_its_winners(
    session: AsyncSession,
    client: httpx.AsyncClient,
    headers: dict[str, str],
    fast_security: SecuritySettings,
) -> None:
    winner = await create_user(session, settings=fast_security)
    finished = await create_contest(session, status=ContestStatus.FINISHED, finalized_at=NOW)
    running = await create_contest(session, status=ContestStatus.ACTIVE)
    await add_participant(
        session,
        contest_id=finished.id,
        user_id=winner.id,
        score=3.0,
        final_rank=1,
        is_winner=True,
    )

    created = await client.post(
        f"{API}/admin/events",
        json=_event_body(contest_id=str(finished.id)),
        headers=headers,
    )
    relinked = await client.patch(
        f"{API}/admin/events/{created.json()['id']}",
        json={"contest_id": str(running.id)},
        headers=headers,
    )
    unknown = await client.patch(
        f"{API}/admin/events/{created.json()['id']}",
        json={"contest_id": str(uuid.uuid4())},
        headers=headers,
    )

    summary = created.json()["winners_summary"]
    assert summary["contest_id"] == str(finished.id)
    assert summary["winners"] == [{"rank": 1, "user_id": str(winner.id), "score": 3.0}]
    assert relinked.json()["winners_summary"] == {}
    assert relinked.json()["contest_id"] == str(running.id)
    assert unknown.json()["code"] == "unknown_contest"


async def test_gallery_photos_are_attached_from_eligible_observations(
    session: AsyncSession,
    client: httpx.AsyncClient,
    headers: dict[str, str],
    fast_security: SecuritySettings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    photo = await observe(session, observer.id, species.id)
    followers_only = await observe(
        session, observer.id, species.id, visibility=ContentVisibility.FOLLOWERS
    )
    created = await client.post(f"{API}/admin/events", json=_event_body(), headers=headers)
    event_id = created.json()["id"]

    attached = await client.post(
        f"{API}/admin/events/{event_id}/gallery",
        json={"observation_id": str(photo.id), "caption": "Anemonlar", "position": 2},
        headers=headers,
    )
    recaptioned = await client.post(
        f"{API}/admin/events/{event_id}/gallery",
        json={"observation_id": str(photo.id), "caption": "Gün doğumu", "position": 1},
        headers=headers,
    )
    refused = await client.post(
        f"{API}/admin/events/{event_id}/gallery",
        json={"observation_id": str(followers_only.id)},
        headers=headers,
    )
    unknown_event = await client.post(
        f"{API}/admin/events/{uuid.uuid4()}/gallery",
        json={"observation_id": str(photo.id)},
        headers=headers,
    )

    assert attached.status_code == 200, attached.text
    (item,) = recaptioned.json()["gallery"]
    assert item["media_id"] == str(photo.media_id)
    assert (item["caption"], item["position"]) == ("Gün doğumu", 1)
    assert item["media"]["display_url"] is not None
    assert refused.status_code == 422
    assert refused.json()["code"] == "observation_not_eligible"
    assert unknown_event.status_code == 404

    await soft_delete(session, photo)
    hidden = await client.get(f"{API}/admin/events/{event_id}", headers=headers)
    assert hidden.json()["gallery"][0]["media"] is None

    removed = await client.delete(
        f"{API}/admin/events/{event_id}/gallery/{photo.media_id}", headers=headers
    )
    removed_again = await client.delete(
        f"{API}/admin/events/{event_id}/gallery/{photo.media_id}", headers=headers
    )
    assert removed.status_code == removed_again.status_code == 204
    await session.commit()
    assert not (await session.scalars(sa.select(EventMedia))).all()
