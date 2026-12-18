"""The badges endpoints: the catalogue, award listings and the moderator operations.

The award fixture gives the owner three awards, oldest first: ``first_discovery``
(no contest), ``contest_podium`` earned in a finalised contest, and
``endemic_hunter`` revoked by a moderator (never listed).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BadgeSettings, Settings
from app.core.enums import UserRole
from app.core.storage import object_storage
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.badges.catalogue import DEFAULT_BADGES
from app.modules.badges.models import Badge, UserBadge
from app.modules.badges.rules import (
    RULE_CONTEST_PRIZE,
    RULE_CONTEST_WINS_COUNT,
    build_rule_registry,
)
from app.modules.contests.enums import ContestStatus
from app.modules.contests.models import Contest
from app.modules.settings.enums import ProfileVisibility
from app.modules.social.enums import FollowStatus
from tests.factories.auth import auth_headers, create_user
from tests.factories.badges import award_badge, create_badge, default_badge_id
from tests.factories.contests import create_contest
from tests.factories.settings import set_user_settings
from tests.factories.social import block, follow

API = "/api/v1"
CATALOGUE_CODES = [
    badge.code for badge in sorted(DEFAULT_BADGES, key=lambda badge: (badge.sort_order, badge.code))
]


@dataclass(frozen=True, slots=True)
class Awards:
    owner: User
    contest: Contest
    first_discovery: UserBadge
    podium: UserBadge
    revoked: UserBadge


async def _set_awarded_at(session: AsyncSession, award: UserBadge, when: datetime) -> None:
    await session.execute(
        sa.update(UserBadge).where(UserBadge.id == award.id).values(awarded_at=when)
    )
    await session.commit()


@pytest.fixture
async def awards(session: AsyncSession) -> Awards:
    owner = await create_user(session)
    moderator = await create_user(session, role=UserRole.MODERATOR)
    contest = await create_contest(
        session,
        slug="manisa-flora-week",
        title="Manisa Endemic Flora Week",
        status=ContestStatus.FINISHED,
        finalized_at=datetime.now(UTC),
    )
    first = await award_badge(
        session, user_id=owner.id, badge_id=default_badge_id("first_discovery")
    )
    podium = await award_badge(
        session,
        user_id=owner.id,
        badge_id=default_badge_id("contest_podium"),
        context_key=str(contest.id),
        contest_id=contest.id,
    )
    revoked = await award_badge(
        session,
        user_id=owner.id,
        badge_id=default_badge_id("endemic_hunter"),
        revoked_by_id=moderator.id,
    )
    start = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    for offset, award in enumerate((first, podium, revoked)):
        await _set_awarded_at(session, award, start + timedelta(days=offset))
    return Awards(owner, contest, first, podium, revoked)


async def _get(
    client: httpx.AsyncClient, path: str, settings: Settings, viewer: User | None = None
) -> httpx.Response:
    headers = auth_headers(settings, viewer) if viewer is not None else {}
    return await client.get(f"{API}{path}", headers=headers)


# --- Catalogue --------------------------------------------------------------------------------


async def test_the_catalogue_lists_active_badges_with_their_criterion(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    custom = await create_badge(
        session, code="spring_botanist", rule_params={"threshold": 5}, sort_order=15
    )
    await session.execute(
        sa.update(Badge).where(Badge.id == custom.id).values(icon_key="badges/spring.svg")
    )
    await create_badge(session, code="retired_badge", is_active=False, sort_order=1)
    await session.commit()

    response = await client.get(f"{API}/badges")

    assert response.status_code == 200
    items = response.json()["items"]
    codes = [item["code"] for item in items]
    assert codes == [CATALOGUE_CODES[0], "spring_botanist", *CATALOGUE_CODES[1:]]
    spring = items[1]
    assert spring == {
        "id": str(custom.id),
        "code": "spring_botanist",
        "name_tr": "Deneme Rozeti",
        "name_en": "Test Badge",
        "description_tr": None,
        "description_en": None,
        "tier": "bronze",
        "icon_url": object_storage.public_url("badges/spring.svg"),
        "is_repeatable": False,
        "sort_order": 15,
        "criterion": {"rule_type": "unique_species_count", "params": {"threshold": 5}},
    }
    expert = next(item for item in items if item["code"] == "expert_flower")
    assert expert["criterion"] == {
        "rule_type": "unique_species_count",
        "params": {"threshold": 10, "category_code": "flower"},
    }
    assert expert["icon_url"] is None
    champion = next(item for item in items if item["code"] == "contest_champion")
    assert champion["is_repeatable"] is True
    assert champion["tier"] == "special"


async def test_icons_of_uploads_or_originals_are_never_served(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await session.execute(
        sa.update(Badge)
        .where(Badge.code == "first_discovery")
        .values(icon_key="ingested/badge_icon/2026/12/system/x.png")
    )
    await session.execute(
        sa.update(Badge)
        .where(Badge.code == "naturalist")
        .values(icon_key="uploads/badge_icon/2026/12/system/y.png")
    )
    await session.commit()

    items = (await client.get(f"{API}/badges")).json()["items"]

    assert all(item["icon_url"] is None for item in items)
    assert "ingested/" not in str(items)
    assert "uploads/" not in str(items)


# --- Own awards -------------------------------------------------------------------------------


async def test_my_badges_need_authentication(client: httpx.AsyncClient) -> None:
    response = await client.get(f"{API}/badges/mine")

    assert response.status_code == 401


async def test_my_badges_are_listed_newest_first_without_revoked_ones(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, awards: Awards
) -> None:
    # Hiding from leaderboards never hides anything from the owner.
    await set_user_settings(session, awards.owner.id, show_in_leaderboards=False)

    response = await _get(client, "/badges/mine", api_settings, awards.owner)

    assert response.status_code == 200
    body = response.json()
    assert body["next_cursor"] is None
    podium, first = body["items"]
    assert podium["id"] == str(awards.podium.id)
    assert podium["badge"] == {
        "id": str(default_badge_id("contest_podium")),
        "code": "contest_podium",
        "name_tr": "Yarışma Kürsüsü",  # noqa: RUF001 - Turkish dotless i
        "name_en": "Contest Podium",
        "tier": "gold",
        "icon_url": None,
        "is_active": True,
    }
    assert podium["contest"] == {
        "id": str(awards.contest.id),
        "slug": "manisa-flora-week",
        "title": "Manisa Endemic Flora Week",
        "status": "finished",
        "finalized_at": podium["contest"]["finalized_at"],
    }
    assert podium["awarded_at"].startswith("2026-05-02")
    assert first["id"] == str(awards.first_discovery.id)
    assert first["badge"]["code"] == "first_discovery"
    assert first["contest"] is None
    assert str(awards.revoked.id) not in response.text


async def test_awards_are_paginated_with_a_cursor(
    client: httpx.AsyncClient, api_settings: Settings, awards: Awards
) -> None:
    headers = auth_headers(api_settings, awards.owner)

    first_page = await client.get(f"{API}/badges/mine", params={"limit": 1}, headers=headers)
    cursor = first_page.json()["next_cursor"]
    second_page = await client.get(
        f"{API}/badges/mine", params={"limit": 1, "cursor": cursor}, headers=headers
    )
    tampered = await client.get(
        f"{API}/badges/mine", params={"cursor": f"{cursor}x"}, headers=headers
    )

    assert [item["id"] for item in first_page.json()["items"]] == [str(awards.podium.id)]
    assert cursor is not None
    assert [item["id"] for item in second_page.json()["items"]] == [str(awards.first_discovery.id)]
    assert second_page.json()["next_cursor"] is None
    assert tampered.status_code == 422
    assert tampered.json()["code"] == "invalid_cursor"


async def test_awards_of_a_retired_badge_stay_with_a_retired_brief(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, awards: Awards
) -> None:
    await session.execute(
        sa.update(Badge).where(Badge.code == "first_discovery").values(is_active=False)
    )
    await session.commit()

    items = (await _get(client, "/badges/mine", api_settings, awards.owner)).json()["items"]

    assert [(item["badge"]["code"], item["badge"]["is_active"]) for item in items] == [
        ("contest_podium", True),
        ("first_discovery", False),
    ]


# --- Other users' awards ----------------------------------------------------------------------


async def test_anyone_sees_the_awards_of_a_public_profile(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, awards: Awards
) -> None:
    stranger = await create_user(session)

    anonymous = await _get(client, f"/users/{awards.owner.id}/badges", api_settings)
    signed_in = await _get(client, f"/users/{awards.owner.id}/badges", api_settings, stranger)

    for response in (anonymous, signed_in):
        assert response.status_code == 200
        items = response.json()["items"]
        assert [item["badge"]["code"] for item in items] == ["contest_podium", "first_discovery"]
        assert items[0]["contest"]["id"] == str(awards.contest.id)


async def test_leaderboard_opt_outs_hide_contest_awards_from_others_only(
    app: FastAPI,
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    awards: Awards,
) -> None:
    """A contest award names its contest (the prize badge, ``awarded_at`` next to the
    contest's ``finalized_at``), whose leaderboard then gives the hidden user's rank
    and score: other viewers see none of them, only awards earned outside contests."""
    await set_user_settings(session, awards.owner.id, show_in_leaderboards=False)
    owner_id = awards.owner.id
    prize = await create_badge(
        session, code="flora_week_prize", rule_type=RULE_CONTEST_PRIZE, rule_params={}
    )
    wins = await create_badge(
        session, code="first_win", rule_type=RULE_CONTEST_WINS_COUNT, rule_params={"threshold": 1}
    )
    plugin = await create_badge(
        session,
        code="three_categories",
        rule_type="species_in_categories",
        rule_params={"categories": 3},
    )
    unregistered = await create_badge(
        session, code="retired_rule_badge", rule_type="retired_rule", rule_params={}
    )
    later = [
        # A prize carries its contest; a wins milestone does not, but follows a finalisation.
        await award_badge(
            session,
            user_id=owner_id,
            badge_id=prize.id,
            context_key=str(awards.contest.id),
            contest_id=awards.contest.id,
        ),
        await award_badge(session, user_id=owner_id, badge_id=wins.id),
        # A registered observation rule (plugin) and a rule type no longer registered.
        await award_badge(session, user_id=owner_id, badge_id=plugin.id),
        await award_badge(session, user_id=owner_id, badge_id=unregistered.id),
    ]
    start = datetime(2026, 5, 4, 12, 0, tzinfo=UTC)
    for offset, award in enumerate(later):
        await _set_awarded_at(session, award, start + timedelta(days=offset))
    app.state.badge_rule_registry = build_rule_registry(
        api_settings.model_copy(
            update={
                "badges": BadgeSettings(
                    rule_plugins=["tests.unit.badges.rule_plugins:SpeciesInCategoriesRule"]
                )
            }
        )
    )
    stranger = await create_user(session)
    path = f"/users/{owner_id}/badges"

    for viewer in (None, stranger):
        response = await _get(client, path, api_settings, viewer)
        assert response.status_code == 200
        items = response.json()["items"]
        assert [item["badge"]["code"] for item in items] == ["three_categories", "first_discovery"]
        assert all(item["contest"] is None for item in items)
        for hidden in (awards.contest.id, prize.id, wins.id, default_badge_id("contest_podium")):
            assert str(hidden) not in response.text
        assert "manisa-flora-week" not in response.text
        # Filtered before the keyset: no page is cut short by hidden awards.
        headers = auth_headers(api_settings, viewer) if viewer is not None else {}
        first_page = await client.get(f"{API}{path}", params={"limit": 1}, headers=headers)
        cursor = first_page.json()["next_cursor"]
        second_page = await client.get(
            f"{API}{path}", params={"limit": 1, "cursor": cursor}, headers=headers
        )
        assert [item["id"] for item in first_page.json()["items"]] == [str(later[2].id)]
        assert [item["id"] for item in second_page.json()["items"]] == [
            str(awards.first_discovery.id)
        ]
        assert second_page.json()["next_cursor"] is None
    expected_own = [
        "retired_rule_badge",
        "three_categories",
        "first_win",
        "flora_week_prize",
        "contest_podium",
        "first_discovery",
    ]
    for own_path in (path, "/badges/mine"):
        own = (await _get(client, own_path, api_settings, awards.owner)).json()["items"]
        assert [item["badge"]["code"] for item in own] == expected_own
        assert own[3]["contest"]["slug"] == own[4]["contest"]["slug"] == "manisa-flora-week"


async def test_draft_contests_are_never_shown(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, awards: Awards
) -> None:
    await session.execute(
        sa.update(Contest)
        .where(Contest.id == awards.contest.id)
        .values(status=ContestStatus.DRAFT, finalized_at=None)
    )
    await session.commit()

    items = (await _get(client, "/badges/mine", api_settings, awards.owner)).json()["items"]

    assert items[0]["contest"] is None


@pytest.mark.parametrize("visibility", [ProfileVisibility.FOLLOWERS, ProfileVisibility.PRIVATE])
async def test_restricted_profiles_show_awards_to_accepted_followers_only(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    awards: Awards,
    visibility: ProfileVisibility,
) -> None:
    await set_user_settings(session, awards.owner.id, profile_visibility=visibility)
    stranger = await create_user(session)
    requester = await create_user(session)
    follower = await create_user(session)
    await follow(session, requester.id, awards.owner.id, status=FollowStatus.PENDING)
    await follow(session, follower.id, awards.owner.id)
    path = f"/users/{awards.owner.id}/badges"

    for viewer in (None, stranger, requester):
        response = await _get(client, path, api_settings, viewer)
        assert response.status_code == 404
        assert response.json()["code"] == "user_not_found"
    allowed = await _get(client, path, api_settings, follower)
    assert allowed.status_code == 200
    assert len(allowed.json()["items"]) == 2


async def test_blocks_in_either_direction_hide_the_awards(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, awards: Awards
) -> None:
    blocked = await create_user(session)
    blocker = await create_user(session)
    await block(session, awards.owner.id, blocked.id)
    await block(session, blocker.id, awards.owner.id)

    for viewer in (blocked, blocker):
        response = await _get(client, f"/users/{awards.owner.id}/badges", api_settings, viewer)
        assert response.status_code == 404
        assert response.json()["code"] == "user_not_found"


async def test_inactive_and_unknown_users_are_not_found(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    targets = [uuid.uuid4()]
    for status in (UserStatus.FROZEN, UserStatus.BANNED, UserStatus.DELETED):
        user = await create_user(session, status=status)
        await award_badge(session, user_id=user.id, badge_id=default_badge_id("first_discovery"))
        targets.append(user.id)

    for user_id in targets:
        response = await _get(client, f"/users/{user_id}/badges", api_settings)
        assert response.status_code == 404
        assert response.json()["code"] == "user_not_found"


# --- Moderators -------------------------------------------------------------------------------


@pytest.fixture
async def moderator(session: AsyncSession) -> User:
    return await create_user(session, role=UserRole.MODERATOR)


def _new_badge(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "code": "spring_botanist",
        "name_tr": "Bahar  Botanikçisi ",
        "name_en": "Spring Botanist",
        "description_en": "Five flowers in spring.",
        "tier": "silver",
        "icon_key": "badges/spring.svg",
        "rule_type": "unique_species_count",
        "rule_params": {"threshold": 5, "category_code": "flower"},
        "sort_order": 25,
    }
    body.update(overrides)
    return body


async def test_moderation_needs_the_badge_permission(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, awards: Awards
) -> None:
    expert = await create_user(session, role=UserRole.EXPERT)
    badge_id = default_badge_id("first_discovery")
    requests = [
        ("GET", f"{API}/admin/badges", None),
        ("POST", f"{API}/admin/badges", _new_badge()),
        ("PATCH", f"{API}/admin/badges/{badge_id}", {"name_en": "Hacked"}),
        ("DELETE", f"{API}/admin/users/{awards.owner.id}/badges/{awards.first_discovery.id}", None),
    ]

    for method, url, body in requests:
        anonymous = await client.request(method, url, json=body)
        assert anonymous.status_code == 401
        for user in (awards.owner, expert):
            denied = await client.request(
                method, url, json=body, headers=auth_headers(api_settings, user)
            )
            assert denied.status_code == 403
            assert denied.json()["code"] == "permission_denied"
    listed = (await client.get(f"{API}/badges")).json()["items"]
    assert "spring_botanist" not in [item["code"] for item in listed]
    assert (
        len((await _get(client, "/badges/mine", api_settings, awards.owner)).json()["items"]) == 2
    )


async def test_a_moderator_creates_a_badge(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, moderator: User
) -> None:
    response = await client.post(
        f"{API}/admin/badges", json=_new_badge(), headers=auth_headers(api_settings, moderator)
    )

    assert response.status_code == 201
    body = response.json()
    assert body["code"] == "spring_botanist"
    assert body["name_tr"] == "Bahar Botanikçisi"
    assert body["description_tr"] is None
    assert body["icon_key"] == "badges/spring.svg"
    assert body["icon_url"] == object_storage.public_url("badges/spring.svg")
    assert body["rule_params"] == {"threshold": 5, "category_code": "flower"}
    assert body["is_repeatable"] is False
    assert body["is_active"] is True
    stored = await session.scalar(sa.select(Badge).where(Badge.code == "spring_botanist"))
    assert stored is not None
    assert stored.rule_params == {"threshold": 5, "category_code": "flower"}
    catalogue = (await client.get(f"{API}/badges")).json()["items"]
    assert "spring_botanist" in [item["code"] for item in catalogue]


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"rule_type": "photo_count"}, None),
        ({"rule_params": {"threshold": 0}}, "threshold: greater_than_equal"),
        ({"rule_params": {"threshold": "5"}}, "threshold: int_type"),
        ({"rule_params": {"threshold": 5, "colour": "crimson-7f"}}, "colour: extra_forbidden"),
        (
            {"rule_type": "contest_winner", "rule_params": {"max_rank": 1}},
            "is_repeatable: repeatable_required",
        ),
    ],
)
async def test_invalid_rules_are_refused(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    moderator: User,
    *,
    overrides: dict[str, object],
    problem: str | None,
) -> None:
    response = await client.post(
        f"{API}/admin/badges",
        json=_new_badge(**overrides),
        headers=auth_headers(api_settings, moderator),
    )

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "invalid_badge_rule"
    if problem is not None:
        assert problem in body["errors"]
    assert "crimson-7f" not in response.text
    assert await session.scalar(sa.select(Badge).where(Badge.code == "spring_botanist")) is None


async def test_codes_and_icon_keys_are_checked(
    client: httpx.AsyncClient, api_settings: Settings, moderator: User
) -> None:
    headers = auth_headers(api_settings, moderator)

    taken = await client.post(
        f"{API}/admin/badges", json=_new_badge(code="first_discovery"), headers=headers
    )
    upload_icon = await client.post(
        f"{API}/admin/badges",
        json=_new_badge(icon_key="uploads/badge_icon/2026/12/system/x.png"),
        headers=headers,
    )
    original_icon = await client.post(
        f"{API}/admin/badges",
        json=_new_badge(icon_key="ingested/badge_icon/2026/12/system/x.png"),
        headers=headers,
    )
    malformed = await client.post(
        f"{API}/admin/badges", json=_new_badge(code="Spring Botanist"), headers=headers
    )

    assert taken.status_code == 409
    assert taken.json()["code"] == "badge_code_taken"
    for response in (upload_icon, original_icon):
        assert response.status_code == 422
        assert response.json()["code"] == "invalid_icon_key"
    assert malformed.status_code == 422
    assert malformed.json()["code"] == "request_validation_failed"


async def test_a_moderator_updates_a_badge(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, moderator: User
) -> None:
    headers = auth_headers(api_settings, moderator)
    badge_id = default_badge_id("curious_explorer")
    before = await session.scalar(sa.select(Badge.updated_at).where(Badge.id == badge_id))

    response = await client.patch(
        f"{API}/admin/badges/{badge_id}",
        json={
            "name_en": "Curious  Explorer II",
            "description_tr": None,
            "tier": "gold",
            "rule_params": {"threshold": 12},
            "sort_order": 21,
            "icon_key": "badges/explorer.svg",
        },
        headers=headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["name_en"] == "Curious Explorer II"
    assert body["name_tr"] == "Meraklı Kâşif"  # noqa: RUF001 - Turkish dotless i
    assert body["description_tr"] is None
    assert body["tier"] == "gold"
    assert body["rule_type"] == "unique_species_count"
    assert body["rule_params"] == {"threshold": 12}
    assert body["sort_order"] == 21
    assert body["icon_url"] == object_storage.public_url("badges/explorer.svg")
    assert before is not None
    assert datetime.fromisoformat(body["updated_at"]) > before
    cleared = await client.patch(
        f"{API}/admin/badges/{badge_id}", json={"icon_key": None}, headers=headers
    )
    assert cleared.json()["icon_key"] is None


async def test_deactivated_badges_leave_the_catalogue_but_not_the_admin_list(
    client: httpx.AsyncClient, api_settings: Settings, moderator: User
) -> None:
    headers = auth_headers(api_settings, moderator)
    badge_id = default_badge_id("naturalist")

    response = await client.patch(
        f"{API}/admin/badges/{badge_id}", json={"is_active": False}, headers=headers
    )

    assert response.status_code == 200
    assert response.json()["is_active"] is False
    catalogue = (await client.get(f"{API}/badges")).json()["items"]
    assert "naturalist" not in [item["code"] for item in catalogue]
    admin_list = (await client.get(f"{API}/admin/badges", headers=headers)).json()["items"]
    assert [item["code"] for item in admin_list] == CATALOGUE_CODES
    assert next(item for item in admin_list if item["code"] == "naturalist")["is_active"] is False


async def test_invalid_updates_are_refused(
    client: httpx.AsyncClient, api_settings: Settings, moderator: User
) -> None:
    headers = auth_headers(api_settings, moderator)
    champion = default_badge_id("contest_champion")

    bad_params = await client.patch(
        f"{API}/admin/badges/{champion}", json={"rule_params": {"max_rank": 0}}, headers=headers
    )
    cleared_name = await client.patch(
        f"{API}/admin/badges/{champion}", json={"name_tr": None}, headers=headers
    )
    rule_type = await client.patch(
        f"{API}/admin/badges/{champion}", json={"rule_type": "contest_prize"}, headers=headers
    )
    unknown = await client.patch(
        f"{API}/admin/badges/{uuid.uuid4()}", json={"name_en": "Ghost"}, headers=headers
    )
    bad_icon = await client.patch(
        f"{API}/admin/badges/{champion}", json={"icon_key": "/etc/passwd"}, headers=headers
    )

    assert bad_params.status_code == 422
    assert bad_params.json()["code"] == "invalid_badge_rule"
    assert "max_rank: greater_than_equal" in bad_params.json()["errors"]
    assert cleared_name.status_code == 422
    assert rule_type.status_code == 422
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "badge_not_found"
    assert bad_icon.status_code == 422
    assert bad_icon.json()["code"] == "invalid_icon_key"


async def test_plugin_rule_types_are_accepted_once_registered(
    app: FastAPI,
    client: httpx.AsyncClient,
    api_settings: Settings,
    moderator: User,
) -> None:
    body = _new_badge(rule_type="species_in_categories", rule_params={"categories": 3})
    headers = auth_headers(api_settings, moderator)

    refused = await client.post(f"{API}/admin/badges", json=body, headers=headers)
    app.state.badge_rule_registry = build_rule_registry(
        api_settings.model_copy(
            update={
                "badges": BadgeSettings(
                    rule_plugins=["tests.unit.badges.rule_plugins:SpeciesInCategoriesRule"]
                )
            }
        )
    )
    accepted = await client.post(f"{API}/admin/badges", json=body, headers=headers)

    assert refused.status_code == 422
    assert refused.json()["code"] == "invalid_badge_rule"
    assert accepted.status_code == 201
    assert accepted.json()["rule_type"] == "species_in_categories"


async def test_a_moderator_revokes_an_award(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    awards: Awards,
    moderator: User,
) -> None:
    url = f"{API}/admin/users/{awards.owner.id}/badges/{awards.first_discovery.id}"
    headers = auth_headers(api_settings, moderator)

    first = await client.delete(url, headers=headers)
    await session.commit()
    revoked_at = await session.scalar(
        sa.select(UserBadge.revoked_at).where(UserBadge.id == awards.first_discovery.id)
    )
    again = await client.delete(url, headers=headers)

    assert first.status_code == 204
    assert again.status_code == 204
    await session.commit()
    row = await session.scalar(
        sa.select(UserBadge)
        .where(UserBadge.id == awards.first_discovery.id)
        .execution_options(populate_existing=True)
    )
    assert row is not None
    assert row.revoked_by_id == moderator.id
    assert row.revoked_at == revoked_at
    items = (await _get(client, "/badges/mine", api_settings, awards.owner)).json()["items"]
    assert [item["badge"]["code"] for item in items] == ["contest_podium"]
    public = (await _get(client, f"/users/{awards.owner.id}/badges", api_settings)).json()
    assert [item["badge"]["code"] for item in public["items"]] == ["contest_podium"]


async def test_revoking_needs_the_owners_award(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    awards: Awards,
    moderator: User,
) -> None:
    other = await create_user(session)
    headers = auth_headers(api_settings, moderator)

    wrong_user = await client.delete(
        f"{API}/admin/users/{other.id}/badges/{awards.podium.id}", headers=headers
    )
    unknown = await client.delete(
        f"{API}/admin/users/{awards.owner.id}/badges/{uuid.uuid4()}", headers=headers
    )

    for response in (wrong_user, unknown):
        assert response.status_code == 404
        assert response.json()["code"] == "award_not_found"
    await session.commit()
    still_live = await session.scalar(
        sa.select(UserBadge.revoked_at)
        .where(UserBadge.id == awards.podium.id)
        .execution_options(populate_existing=True)
    )
    assert still_live is None
