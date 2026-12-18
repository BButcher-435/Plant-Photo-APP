"""The journal endpoints: own journal, other users' journals and the inventory.

The journal is filled through the real ``agenda`` consumer. The owner's
journal holds four entries of two species:

=====  ======  ==========  ==========  ======================
entry  day     species     visibility  first of species
=====  ======  ==========  ==========  ======================
p1     1       flower      public      yes
f2     2       flower      followers   no
x3     3       tree        private     yes (tree is endemic)
p4     4       tree        public      no
=====  ======  ==========  ==========  ======================
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.core.pagination import cursor_codec
from app.core.storage import Bucket, object_storage
from app.modules.agenda import service as agenda_service
from app.modules.agenda.consumers import AgendaDeps, handle
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.settings.enums import ProfileVisibility
from app.modules.social.enums import FollowStatus
from app.modules.species.models import TaxonCategory
from app.modules.species.service import SpeciesBrief
from tests.factories.agenda import create_verified_observation
from tests.factories.auth import auth_headers, create_user
from tests.factories.events import envelope, verified_event
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.settings import set_user_settings
from tests.factories.social import block, follow
from tests.factories.species import create_species
from tests.factories.verification import set_observation
from tests.privacy import assert_no_raw_location

API = "/api/v1"
DAY_ONE = datetime(2026, 4, 1, 8, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Journal:
    owner: User
    flower: SpeciesBrief
    tree: SpeciesBrief
    # Observation ids by entry name (see the module docstring).
    ids: dict[str, uuid.UUID]

    def names(self, body: dict[str, Any]) -> list[str]:
        by_id = {str(value): key for key, value in self.ids.items()}
        return [by_id[item["observation_id"]] for item in body["items"]]


@pytest.fixture
async def journal(
    client: httpx.AsyncClient,
    session: AsyncSession,
    deps: AgendaDeps,
    *,
    observer: User,
    flower: SpeciesBrief,
    tree: SpeciesBrief,
) -> Journal:
    layout = [
        ("p1", flower, ContentVisibility.PUBLIC),
        ("f2", flower, ContentVisibility.FOLLOWERS),
        ("x3", tree, ContentVisibility.PRIVATE),
        ("p4", tree, ContentVisibility.PUBLIC),
    ]
    ids: dict[str, uuid.UUID] = {}
    for day, (name, species, visibility) in enumerate(layout):
        observation = await create_verified_observation(
            session,
            user_id=observer.id,
            species_id=species.id,
            observed_at=DAY_ONE + timedelta(days=day),
            visibility=visibility,
        )
        await handle(envelope(verified_event(observation)), deps=deps)
        ids[name] = observation.id
    return Journal(owner=observer, flower=flower, tree=tree, ids=ids)


def _headers(settings: Settings, user: User | None) -> dict[str, str]:
    return auth_headers(settings, user) if user is not None else {}


async def _user_journal(
    client: httpx.AsyncClient,
    settings: Settings,
    owner: User,
    viewer: User | None,
    *,
    suffix: str = "",
    **params: Any,
) -> httpx.Response:
    return await client.get(
        f"{API}/users/{owner.id}/journal{suffix}",
        params=params,
        headers=_headers(settings, viewer),
    )


# --- Own journal ----------------------------------------------------------------------------


async def test_the_owner_sees_every_entry_newest_first(
    client: httpx.AsyncClient, api_settings: Settings, journal: Journal
) -> None:
    response = await client.get(f"{API}/journal", headers=auth_headers(api_settings, journal.owner))

    assert response.status_code == 200, response.text
    body = response.json()
    assert journal.names(body) == ["p4", "x3", "f2", "p1"]
    assert [item["is_first_of_species"] for item in body["items"]] == [False, True, False, True]
    assert body["next_cursor"] is None


async def test_items_show_the_species_photo_and_public_location_only(
    client: httpx.AsyncClient, api_settings: Settings, journal: Journal
) -> None:
    response = await client.get(
        f"{API}/journal", params={"limit": 1}, headers=auth_headers(api_settings, journal.owner)
    )

    (item,) = response.json()["items"]
    assert set(item) == {
        "observation_id",
        "species",
        "category_code",
        "observed_at",
        "is_first_of_species",
        "media",
        "location",
    }
    assert item["species"] == {
        "id": str(journal.tree.id),
        "scientific_name": journal.tree.scientific_name,
        "common_name_tr": None,
        "common_name_en": None,
        "category_code": "tree",
        "is_endemic": True,
        "is_protected": False,
        "is_location_sensitive": True,
    }
    assert item["category_code"] == "tree"
    assert datetime.fromisoformat(item["observed_at"]) == DAY_ONE + timedelta(days=3)
    public_bucket = object_storage.bucket_name(Bucket.PUBLIC)
    assert public_bucket in item["media"]["thumb_url"]
    assert public_bucket in item["media"]["display_url"]
    location = item["location"]
    # Sensitive by default (create_observation): the res-6 cell centre.
    assert location["visibility"] == "generalized"
    assert location["cell"]["resolution"] == 6
    assert location["public_altitude_m"] is None
    assert_no_raw_location(
        response.json(),
        latitude=SPIL_LATITUDE,
        longitude=SPIL_LONGITUDE,
        altitude_m=SPIL_ALTITUDE_M,
    )


async def test_pages_follow_the_cursor(
    client: httpx.AsyncClient, api_settings: Settings, journal: Journal
) -> None:
    headers = auth_headers(api_settings, journal.owner)

    first = (await client.get(f"{API}/journal", params={"limit": 3}, headers=headers)).json()
    second = (
        await client.get(
            f"{API}/journal",
            params={"limit": 3, "cursor": first["next_cursor"]},
            headers=headers,
        )
    ).json()

    assert journal.names(first) == ["p4", "x3", "f2"]
    assert journal.names(second) == ["p1"]
    assert second["next_cursor"] is None


async def test_a_tampered_or_foreign_cursor_is_rejected(
    client: httpx.AsyncClient, api_settings: Settings, journal: Journal
) -> None:
    headers = auth_headers(api_settings, journal.owner)
    first = (await client.get(f"{API}/journal", params={"limit": 1}, headers=headers)).json()
    cursor = first["next_cursor"]
    tampered = cursor[:-2] + ("AA" if not cursor.endswith("AA") else "BB")
    foreign = cursor_codec(api_settings.security).encode(
        "notifications", [DAY_ONE, journal.ids["p1"]]
    )

    for bad in (tampered, foreign):
        response = await client.get(f"{API}/journal", params={"cursor": bad}, headers=headers)
        assert response.status_code == 422
        assert response.json()["code"] == "invalid_cursor"


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"category": "tree"}, ["p4", "x3"]),
        ({"category": "insect"}, []),
        ({"category": "flower", "limit": 1}, ["f2"]),
    ],
)
async def test_the_journal_filters_by_category(
    client: httpx.AsyncClient,
    api_settings: Settings,
    journal: Journal,
    params: dict[str, Any],
    expected: list[str],
) -> None:
    response = await client.get(
        f"{API}/journal", params=params, headers=auth_headers(api_settings, journal.owner)
    )

    assert journal.names(response.json()) == expected


async def test_the_journal_filters_by_species(
    client: httpx.AsyncClient, api_settings: Settings, journal: Journal
) -> None:
    response = await client.get(
        f"{API}/journal",
        params={"species_id": str(journal.flower.id)},
        headers=auth_headers(api_settings, journal.owner),
    )

    assert journal.names(response.json()) == ["f2", "p1"]


async def test_a_deleted_observation_disappears_before_its_event_is_processed(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, journal: Journal
) -> None:
    await set_observation(session, journal.ids["p1"], deleted_at=datetime.now(UTC))

    owner = await client.get(f"{API}/journal", headers=auth_headers(api_settings, journal.owner))
    anonymous = await _user_journal(client, api_settings, journal.owner, None)

    assert journal.names(owner.json()) == ["p4", "x3", "f2"]
    assert journal.names(anonymous.json()) == ["p4"]


async def test_the_own_journal_needs_authentication(client: httpx.AsyncClient) -> None:
    for path in ("/journal", "/journal/summary"):
        response = await client.get(f"{API}{path}")
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"].startswith("Bearer")


# --- Other users' journals --------------------------------------------------------------------


async def test_anonymous_visitors_and_strangers_see_public_entries_only(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, journal: Journal
) -> None:
    stranger = await create_user(session)

    for viewer in (None, stranger):
        response = await _user_journal(client, api_settings, journal.owner, viewer)
        assert response.status_code == 200, response.text
        assert journal.names(response.json()) == ["p4", "p1"]


async def test_other_viewers_see_first_sightings_among_the_visible_entries_only(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, journal: Journal
) -> None:
    follower = await create_user(session)
    await follow(session, follower.id, journal.owner.id)

    anonymous = await _user_journal(client, api_settings, journal.owner, None)
    followed = await _user_journal(client, api_settings, journal.owner, follower)
    filtered = await _user_journal(
        client, api_settings, journal.owner, None, species_id=str(journal.tree.id)
    )

    # The tree's stored first sighting is the private x3; p4 is the first one an
    # anonymous visitor (or a follower) can see, so it must not say False: that
    # would reveal an earlier hidden sighting.
    assert journal.names(anonymous.json()) == ["p4", "p1"]
    assert [item["is_first_of_species"] for item in anonymous.json()["items"]] == [True, True]
    assert journal.names(followed.json()) == ["p4", "f2", "p1"]
    assert [item["is_first_of_species"] for item in followed.json()["items"]] == [
        True,
        False,
        True,
    ]
    assert journal.names(filtered.json()) == ["p4"]
    assert filtered.json()["items"][0]["is_first_of_species"] is True


async def test_a_hidden_earlier_sighting_is_not_revealed_to_other_viewers(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    api_settings: Settings,
    deps: AgendaDeps,
    observer: User,
    flower: SpeciesBrief,
) -> None:
    # A private sighting of the species first, a public one weeks later.
    for day, visibility in ((0, ContentVisibility.PRIVATE), (40, ContentVisibility.PUBLIC)):
        observation = await create_verified_observation(
            session,
            user_id=observer.id,
            species_id=flower.id,
            observed_at=DAY_ONE + timedelta(days=day),
            visibility=visibility,
        )
        await handle(envelope(verified_event(observation)), deps=deps)

    listing = await _user_journal(client, api_settings, observer, None)
    summary = await _user_journal(client, api_settings, observer, None, suffix="/summary")
    own = await client.get(f"{API}/journal", headers=auth_headers(api_settings, observer))

    (item,) = listing.json()["items"]
    assert item["is_first_of_species"] is True
    totals = summary.json()["totals"]
    assert totals["unique_species"] == totals["first_sightings"] == 1
    # The owner still sees the real first sighting (the private one).
    assert [entry["is_first_of_species"] for entry in own.json()["items"]] == [False, True]


async def test_accepted_followers_also_see_followers_entries(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, journal: Journal
) -> None:
    follower = await create_user(session)
    requester = await create_user(session)
    await follow(session, follower.id, journal.owner.id)
    await follow(session, requester.id, journal.owner.id, status=FollowStatus.PENDING)

    followed = await _user_journal(client, api_settings, journal.owner, follower)
    pending = await _user_journal(client, api_settings, journal.owner, requester)

    assert journal.names(followed.json()) == ["p4", "f2", "p1"]
    assert journal.names(pending.json()) == ["p4", "p1"]


async def test_the_visibility_filter_is_applied_before_pagination(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, journal: Journal
) -> None:
    first = await _user_journal(client, api_settings, journal.owner, None, limit=1)
    second = await _user_journal(
        client, api_settings, journal.owner, None, limit=1, cursor=first.json()["next_cursor"]
    )

    assert journal.names(first.json()) == ["p4"]
    assert journal.names(second.json()) == ["p1"]
    assert second.json()["next_cursor"] is None


async def test_an_entry_whose_observation_became_private_is_hidden_from_others(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, journal: Journal
) -> None:
    await set_observation(session, journal.ids["p4"], visibility=ContentVisibility.PRIVATE)

    anonymous = await _user_journal(client, api_settings, journal.owner, None)
    owner = await _user_journal(client, api_settings, journal.owner, journal.owner)

    assert journal.names(anonymous.json()) == ["p1"]
    assert journal.names(owner.json()) == ["p4", "x3", "f2", "p1"]


async def test_the_owner_sees_everything_through_the_users_path(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, journal: Journal
) -> None:
    await set_user_settings(
        session,
        journal.owner.id,
        show_journal_publicly=False,
        profile_visibility=ProfileVisibility.PRIVATE,
    )

    response = await _user_journal(client, api_settings, journal.owner, journal.owner)

    assert journal.names(response.json()) == ["p4", "x3", "f2", "p1"]


async def test_a_journal_hidden_by_its_owner_is_not_found_for_everyone_else(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, journal: Journal
) -> None:
    follower = await create_user(session)
    await follow(session, follower.id, journal.owner.id)
    await set_user_settings(session, journal.owner.id, show_journal_publicly=False)

    for viewer in (None, follower):
        for suffix in ("", "/summary"):
            response = await _user_journal(
                client, api_settings, journal.owner, viewer, suffix=suffix
            )
            assert response.status_code == 404
            assert response.json()["code"] == "user_not_found"


@pytest.mark.parametrize("profile", [ProfileVisibility.FOLLOWERS, ProfileVisibility.PRIVATE])
async def test_a_restricted_profile_shows_its_journal_to_accepted_followers_only(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    journal: Journal,
    profile: ProfileVisibility,
) -> None:
    follower = await create_user(session)
    stranger = await create_user(session)
    await follow(session, follower.id, journal.owner.id)
    await set_user_settings(session, journal.owner.id, profile_visibility=profile)

    for viewer in (None, stranger):
        response = await _user_journal(client, api_settings, journal.owner, viewer)
        assert response.status_code == 404
        assert response.json()["code"] == "user_not_found"
    followed = await _user_journal(client, api_settings, journal.owner, follower)
    assert journal.names(followed.json()) == ["p4", "f2", "p1"]


@pytest.mark.parametrize("direction", ["owner_blocks_viewer", "viewer_blocks_owner"])
async def test_blocks_hide_the_journal_in_both_directions(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    journal: Journal,
    direction: str,
) -> None:
    viewer = await create_user(session)
    await follow(session, viewer.id, journal.owner.id)
    if direction == "owner_blocks_viewer":
        await block(session, journal.owner.id, viewer.id)
    else:
        await block(session, viewer.id, journal.owner.id)

    for suffix in ("", "/summary"):
        response = await _user_journal(client, api_settings, journal.owner, viewer, suffix=suffix)
        assert response.status_code == 404
        assert response.json()["code"] == "user_not_found"


@pytest.mark.parametrize("status", [UserStatus.FROZEN, UserStatus.BANNED])
async def test_journals_of_inactive_accounts_are_not_found(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    journal: Journal,
    status: UserStatus,
) -> None:
    viewer = await create_user(session)
    await follow(session, viewer.id, journal.owner.id)
    await set_user_status(session, journal.owner, status)

    for who in (None, viewer):
        response = await _user_journal(client, api_settings, journal.owner, who)
        assert response.status_code == 404
        assert response.json()["code"] == "user_not_found"


async def test_anonymised_and_unknown_users_are_not_found(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    anonymised = await create_user(session, status=UserStatus.DELETED)

    for user_id in (anonymised.id, uuid.uuid4()):
        for suffix in ("/journal", "/journal/summary"):
            response = await client.get(f"{API}/users/{user_id}{suffix}")
            assert response.status_code == 404
            assert response.json()["code"] == "user_not_found"


# --- Summary ----------------------------------------------------------------------------------


def _species_tally(species: SpeciesBrief, observations: int, day: int) -> dict[str, Any]:
    return {
        "species": {
            "id": str(species.id),
            "scientific_name": species.scientific_name,
            "common_name_tr": species.common_name_tr,
            "common_name_en": species.common_name_en,
            "category_code": species.category_code,
            "is_endemic": species.is_endemic,
            "is_protected": species.is_protected,
            "is_location_sensitive": species.is_location_sensitive,
        },
        "observations": observations,
        "first_observed_at": (DAY_ONE + timedelta(days=day)).isoformat().replace("+00:00", "Z"),
    }


def _normalised(body: dict[str, Any]) -> dict[str, Any]:
    for category in body["categories"]:
        for tally in category["species"]:
            stamp = datetime.fromisoformat(tally["first_observed_at"])
            tally["first_observed_at"] = stamp.isoformat().replace("+00:00", "Z")
    return body


async def test_the_owner_summary_is_the_whole_inventory(
    client: httpx.AsyncClient, api_settings: Settings, journal: Journal
) -> None:
    response = await client.get(
        f"{API}/journal/summary", headers=auth_headers(api_settings, journal.owner)
    )

    assert response.status_code == 200, response.text
    assert _normalised(response.json()) == {
        "totals": {
            "observations": 4,
            "unique_species": 2,
            "first_sightings": 2,
            "endemic_species": 1,
        },
        "categories": [
            {
                "category_code": "flower",
                "name_tr": "Çiçek",
                "name_en": "Flower",
                "observations": 2,
                "unique_species": 1,
                "species": [_species_tally(journal.flower, 2, 0)],
            },
            {
                "category_code": "tree",
                "name_tr": "Ağaç",
                "name_en": "Tree",
                "observations": 2,
                "unique_species": 1,
                "species": [_species_tally(journal.tree, 2, 2)],
            },
        ],
    }


async def test_another_viewer_summary_counts_only_visible_entries(
    client: httpx.AsyncClient, api_settings: Settings, journal: Journal
) -> None:
    response = await _user_journal(client, api_settings, journal.owner, None, suffix="/summary")

    body = _normalised(response.json())
    assert body["totals"] == {
        "observations": 2,
        "unique_species": 2,
        # First sightings among the visible entries: p1 (flower) and p4 (tree). The
        # tree's stored first sighting (x3) is private and must not lower the count.
        "first_sightings": 2,
        "endemic_species": 1,
    }
    assert [category["species"] for category in body["categories"]] == [
        [_species_tally(journal.flower, 1, 0)],
        [_species_tally(journal.tree, 1, 3)],
    ]


async def test_categories_follow_the_display_order(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    deps: AgendaDeps,
    observer: User,
) -> None:
    for code in ("mountain", "insect", "plant"):
        species = await create_species(session, category_code=code)
        observation = await create_verified_observation(
            session, user_id=observer.id, species_id=species.id
        )
        await handle(envelope(verified_event(observation)), deps=deps)

    response = await client.get(
        f"{API}/journal/summary", headers=auth_headers(api_settings, observer)
    )

    assert [category["category_code"] for category in response.json()["categories"]] == [
        "plant",
        "insect",
        "mountain",
    ]


async def test_an_empty_journal_has_an_empty_summary(
    client: httpx.AsyncClient, api_settings: Settings, observer: User
) -> None:
    response = await client.get(
        f"{API}/journal/summary", headers=auth_headers(api_settings, observer)
    )

    assert response.json() == {
        "totals": {
            "observations": 0,
            "unique_species": 0,
            "first_sightings": 0,
            "endemic_species": 0,
        },
        "categories": [],
    }


async def set_user_status(session: AsyncSession, user: User, status: UserStatus) -> None:
    """Change an account's status (as moderation would)."""
    await session.commit()
    await session.execute(sa.update(User).where(User.id == user.id).values(status=status))
    await session.commit()


async def test_an_inactive_category_follows_the_active_ones_without_names(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    deps: AgendaDeps,
    observer: User,
    flower: SpeciesBrief,
) -> None:
    rock = await create_species(session, category_code="rock")
    for species in (rock, flower):
        observation = await create_verified_observation(
            session, user_id=observer.id, species_id=species.id
        )
        await handle(envelope(verified_event(observation)), deps=deps)
    # taxon_categories is reference data the truncation keeps: restore it.
    await session.execute(
        sa.update(TaxonCategory).where(TaxonCategory.code == "rock").values(is_active=False)
    )
    await session.commit()
    try:
        response = await client.get(
            f"{API}/journal/summary", headers=auth_headers(api_settings, observer)
        )
    finally:
        await session.execute(
            sa.update(TaxonCategory).where(TaxonCategory.code == "rock").values(is_active=True)
        )
        await session.commit()

    categories = response.json()["categories"]
    assert [(c["category_code"], c["name_tr"], c["name_en"]) for c in categories] == [
        ("flower", "Çiçek", "Flower"),
        ("rock", None, None),
    ]


async def test_a_category_lists_a_bounded_number_of_species_earliest_first(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    deps: AgendaDeps,
    observer: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(agenda_service, "SUMMARY_SPECIES_PER_CATEGORY_MAX", 2)
    species = [await create_species(session, category_code="flower") for _ in range(3)]
    for day, item in zip((5, 1, 3), species, strict=True):
        observation = await create_verified_observation(
            session,
            user_id=observer.id,
            species_id=item.id,
            observed_at=DAY_ONE + timedelta(days=day),
        )
        await handle(envelope(verified_event(observation)), deps=deps)

    response = await client.get(
        f"{API}/journal/summary", headers=auth_headers(api_settings, observer)
    )

    (category,) = response.json()["categories"]
    assert category["unique_species"] == 3
    assert category["observations"] == 3
    assert [tally["species"]["id"] for tally in category["species"]] == [
        str(species[1].id),
        str(species[2].id),
    ]
    assert response.json()["totals"]["unique_species"] == 3
