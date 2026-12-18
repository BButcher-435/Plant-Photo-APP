"""Note posts through the API: creation, moderation outcomes, reading, editing, deleting
and the author's post list (contract 7.3, 7.1.3, 15.5)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User, UserProfile
from app.modules.settings.enums import ProfileVisibility
from app.modules.social import service
from app.modules.social.enums import ContentStatus, ReportReason, ReportTargetType
from app.modules.social.models import Post
from tests.factories.auth import create_user
from tests.factories.feed import create_observation_post
from tests.factories.moderation import REJECT_ALL_TEXT, REVIEW_ALL_TEXT, UNAVAILABLE_TEXT
from tests.factories.settings import set_user_settings
from tests.factories.social import block, create_post, create_report
from tests.factories.species import create_species
from tests.integration.social.helpers import (
    API,
    NOTE_TEXT,
    create_note,
    events_of,
    headers,
    recount_profiles,
    system_reports,
)
from tests.privacy import assert_no_personal_data

pytestmark = pytest.mark.usefixtures("counters_consistent")


async def _post(session: AsyncSession, post_id: str) -> Post:
    await session.commit()
    found = await session.scalar(
        sa.select(Post)
        .where(Post.id == uuid.UUID(post_id))
        .execution_options(populate_existing=True)
    )
    assert found is not None
    return found


async def _post_count(session: AsyncSession, user: User) -> int:
    await session.commit()
    count = await session.scalar(
        sa.select(UserProfile.post_count).where(UserProfile.user_id == user.id)
    )
    return int(count or 0)


async def _get(
    client: httpx.AsyncClient, settings: Settings, post_id: str, viewer: User | None
) -> httpx.Response:
    return await client.get(f"{API}/posts/{post_id}", headers=headers(settings, viewer))


# --- Creating ---------------------------------------------------------------------------------


async def test_a_note_is_published_with_its_event_and_counted(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security, display_name="Ayşe")

    card = await create_note(client, api_settings, author, visibility="followers")

    post = card["post"]
    assert post["kind"] == "note"
    assert post["body"] == NOTE_TEXT
    assert post["visibility"] == "followers"
    assert post["status"] == "published"
    assert post["moderation_reason"] is None
    assert (post["like_count"], post["comment_count"], post["bookmark_count"]) == (0, 0, 0)
    assert card["author"]["id"] == str(author.id)
    assert card["observation"] is None
    assert card["media"] == []
    assert await _post_count(session, author) == 1
    events = await events_of(session, "post.state_changed")
    assert events == [{"post_id": post["id"], "author_id": str(author.id), "change": "published"}]
    assert_no_personal_data(card, emails=[author.email or ""])


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"kind": "note"}, "invalid_post"),
        ({"kind": "note", "body": "   "}, "invalid_post"),
        ({"kind": "note", "body": "Merhaba", "media_ids": [str(uuid.uuid4())]}, "invalid_post"),
        ({"kind": "photo", "body": "Merhaba"}, "invalid_post"),
        # Rules the request schema publishes (contract 16.2) are request validation errors.
        ({"kind": "note", "body": "Merhaba", "visibility": "private"}, "request_validation_failed"),
        ({"kind": "photo", "media_ids": [str(uuid.uuid4())] * 2}, "request_validation_failed"),
        (
            {"kind": "photo", "media_ids": [str(uuid.uuid4()) for _ in range(5)]},
            "request_validation_failed",
        ),
        ({"kind": "video", "body": "Merhaba"}, "request_validation_failed"),
        ({"kind": "note", "body": "Merhaba", "extra": 1}, "request_validation_failed"),
        ({"kind": "note", "body": "Gizli\u202emetin"}, "request_validation_failed"),
        ({"kind": "note", "body": "x" * 5001}, "request_validation_failed"),
    ],
)
async def test_invalid_post_bodies_are_rejected_without_writing(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    payload: dict[str, Any],
    code: str,
) -> None:
    author = await create_user(session, settings=api_settings.security)

    response = await client.post(
        f"{API}/posts", json=payload, headers=headers(api_settings, author)
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == code
    if code == "request_validation_failed" and payload.get("kind") != "video":
        locations = {tuple(error["loc"]) for error in response.json()["errors"]}
        assert locations & {("body", field) for field in payload}, locations
    assert await session.scalar(sa.select(sa.func.count()).select_from(Post)) == 0


@pytest.mark.parametrize("social_overrides", [{"post_body_max_chars": 10}])
async def test_the_configured_body_limit_is_enforced(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)

    response = await client.post(
        f"{API}/posts",
        json={"kind": "note", "body": "Bu metin on karakterden uzun."},
        headers=headers(api_settings, author),
    )

    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_failed"
    assert response.json()["errors"][0]["loc"] == ["body", "body"]


async def test_posting_needs_authentication(client: httpx.AsyncClient) -> None:
    response = await client.post(f"{API}/posts", json={"kind": "note", "body": "Merhaba"})

    assert response.status_code == 401


@pytest.mark.parametrize("text_rules", [[REJECT_ALL_TEXT]])
async def test_a_rejected_note_is_422_and_stores_nothing(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)

    response = await client.post(
        f"{API}/posts",
        json={"kind": "note", "body": NOTE_TEXT},
        headers=headers(api_settings, author),
    )

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "content_rejected"
    assert body["rule"] == "reject_all_text"
    assert NOTE_TEXT not in response.text
    assert await session.scalar(sa.select(sa.func.count()).select_from(Post)) == 0
    assert await events_of(session, "post.state_changed") == []


@pytest.mark.parametrize(
    ("text_rules", "rule", "code", "reason"),
    [
        ([REVIEW_ALL_TEXT], "review_all_text", "review_all_text_hit", ReportReason.HARASSMENT),
        (
            [UNAVAILABLE_TEXT],
            "moderation_unavailable",
            "moderation_unavailable",
            ReportReason.OTHER,
        ),
    ],
)
async def test_a_doubtful_note_is_held_with_a_system_report(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    rule: str,
    code: str,
    reason: ReportReason,
) -> None:
    author = await create_user(session, settings=api_settings.security)
    stranger = await create_user(session, settings=api_settings.security)

    card = await create_note(client, api_settings, author)

    post_id = card["post"]["id"]
    assert card["post"]["status"] == "held"
    assert card["post"]["moderation_reason"] == code
    stored = await _post(session, post_id)
    assert (stored.status, stored.is_feed_eligible) == (ContentStatus.HELD, False)
    assert await _post_count(session, author) == 0
    assert await events_of(session, "post.state_changed") == []
    (report,) = await system_reports(session, post_id)
    assert (report.rule_name, report.reason, report.target_owner_id) == (rule, reason, author.id)
    assert report.reporter_id is None
    assert report.details == f"automatic: {rule} ({code})"
    assert report.priority == (1 if reason is ReportReason.HARASSMENT else 3)
    # Invisible to others, visible with its status to the author.
    assert (await _get(client, api_settings, post_id, stranger)).status_code == 404
    assert (await _get(client, api_settings, post_id, None)).status_code == 404
    own = await _get(client, api_settings, post_id, author)
    assert own.status_code == 200
    assert own.json()["post"]["status"] == "held"


# --- Reading --------------------------------------------------------------------------------


async def test_post_visibility_follows_the_post_and_the_author(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    security = api_settings.security
    author = await create_user(session, settings=security)
    follower = await create_user(session, settings=security)
    stranger = await create_user(session, settings=security)
    blocked = await create_user(session, settings=security)
    response = await client.put(
        f"{API}/users/{author.id}/follow", headers=headers(api_settings, follower)
    )
    assert response.json() == {"status": "accepted"}
    public = (await create_note(client, api_settings, author))["post"]["id"]
    followers = (await create_note(client, api_settings, author, visibility="followers"))["post"][
        "id"
    ]
    await block(session, author.id, blocked.id)

    for viewer, expected in (
        (None, {public}),
        (stranger, {public}),
        (follower, {public, followers}),
        (author, {public, followers}),
        (blocked, set()),
    ):
        visible = {
            post_id
            for post_id in (public, followers)
            if (await _get(client, api_settings, post_id, viewer)).status_code == 200
        }
        assert visible == expected, viewer
    reply = await _get(client, api_settings, followers, stranger)
    assert reply.json()["code"] == "post_not_found"


async def test_a_private_profile_shows_its_posts_to_accepted_followers_only(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    stranger = await create_user(session, settings=api_settings.security)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    await set_user_settings(session, author.id, profile_visibility=ProfileVisibility.PRIVATE)

    assert (await _get(client, api_settings, post_id, stranger)).status_code == 404
    assert (await _get(client, api_settings, post_id, None)).status_code == 404
    assert (await _get(client, api_settings, post_id, author)).status_code == 200


async def test_posts_of_non_active_authors_are_hidden(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    viewer = await create_user(session, settings=api_settings.security)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    await session.execute(
        sa.update(User).where(User.id == author.id).values(status=UserStatus.FROZEN)
    )
    await session.commit()

    assert (await _get(client, api_settings, post_id, viewer)).status_code == 404


# --- Editing --------------------------------------------------------------------------------


async def test_a_clean_edit_changes_the_body_and_marks_it_edited(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]

    response = await client.patch(
        f"{API}/posts/{post_id}",
        json={"body": "Akşam yürüyüşü de güzeldi."},
        headers=headers(api_settings, author),
    )

    assert response.status_code == 200, response.text
    post = response.json()["post"]
    assert post["body"] == "Akşam yürüyüşü de güzeldi."
    assert post["edited_at"] is not None
    assert post["status"] == "published"
    stored = await _post(session, post_id)
    assert stored.revision == 0
    assert [event["change"] for event in await events_of(session, "post.state_changed")] == [
        "published"
    ]


async def test_a_visibility_edit_bumps_the_revision_and_records_an_event(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]

    response = await client.patch(
        f"{API}/posts/{post_id}",
        json={"visibility": "followers"},
        headers=headers(api_settings, author),
    )

    assert response.status_code == 200
    assert response.json()["post"]["visibility"] == "followers"
    assert response.json()["post"]["edited_at"] is None
    stored = await _post(session, post_id)
    assert (stored.visibility, stored.revision) == (ContentVisibility.FOLLOWERS, 1)
    changes = [event["change"] for event in await events_of(session, "post.state_changed")]
    assert changes == ["published", "visibility_changed"]


async def _seed_post(
    session: AsyncSession, author: User, *, status: ContentStatus, body: str = "Eski metin"
) -> str:
    post = await create_post(session, author_id=author.id, body=body, status=status)
    await recount_profiles(session)
    return str(post.id)


@pytest.mark.parametrize("text_rules", [[REVIEW_ALL_TEXT]])
async def test_a_doubtful_edit_holds_a_published_post(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    post_id = await _seed_post(session, author, status=ContentStatus.PUBLISHED)
    assert await _post_count(session, author) == 1

    response = await client.patch(
        f"{API}/posts/{post_id}",
        json={"body": "Biraz şüpheli bir metin."},
        headers=headers(api_settings, author),
    )

    assert response.status_code == 200, response.text
    assert response.json()["post"]["status"] == "held"
    stored = await _post(session, post_id)
    assert (stored.status, stored.revision, stored.is_feed_eligible) == (
        ContentStatus.HELD,
        1,
        False,
    )
    assert await _post_count(session, author) == 0
    changes = [event["change"] for event in await events_of(session, "post.state_changed")]
    assert changes == ["held"]
    assert len(await system_reports(session, post_id)) == 1


async def test_a_clean_edit_never_publishes_a_held_post(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    post_id = await _seed_post(session, author, status=ContentStatus.HELD)

    response = await client.patch(
        f"{API}/posts/{post_id}",
        json={"body": "Temiz bir metin."},
        headers=headers(api_settings, author),
    )

    assert response.status_code == 200
    assert response.json()["post"]["status"] == "held"
    assert response.json()["post"]["body"] == "Temiz bir metin."
    assert (await _post(session, post_id)).revision == 0
    assert await events_of(session, "post.state_changed") == []


@pytest.mark.parametrize("text_rules", [[REJECT_ALL_TEXT]])
async def test_a_rejected_edit_changes_nothing(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    created = await _seed_post(session, author, status=ContentStatus.PUBLISHED)

    response = await client.patch(
        f"{API}/posts/{created}", json={"body": "Yeni metin"}, headers=headers(api_settings, author)
    )

    assert response.status_code == 422
    assert response.json()["code"] == "content_rejected"
    assert (await _post(session, created)).body == "Eski metin"


async def test_edit_errors(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    other = await create_user(session, settings=api_settings.security)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]

    async def patch(user: User, payload: dict[str, Any]) -> httpx.Response:
        return await client.patch(
            f"{API}/posts/{post_id}", json=payload, headers=headers(api_settings, user)
        )

    assert (await patch(author, {})).json()["code"] == "empty_update"
    assert (await patch(author, {"body": None})).json()["code"] == "invalid_post"
    private = (await patch(author, {"visibility": "private"})).json()
    assert private["code"] == "request_validation_failed"
    assert [error["loc"] for error in private["errors"]] == [["body", "visibility"]]
    assert (await patch(author, {"visibility": None})).status_code == 422
    assert (await patch(other, {"body": "Başka bir metin"})).json()["code"] == "post_not_found"
    await session.execute(
        sa.update(Post)
        .where(Post.id == uuid.UUID(post_id))
        .values(status=ContentStatus.REMOVED, is_feed_eligible=False, moderation_reason="moderator")
    )
    await session.commit()
    await recount_profiles(session)
    removed = await patch(author, {"body": "Yeni metin"})
    assert (removed.status_code, removed.json()["code"]) == (409, "post_removed")


async def test_the_visibility_of_an_observation_post_is_not_editable(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    species = await create_species(session)
    seeded = await create_observation_post(session, author_id=author.id, species_id=species.id)
    await recount_profiles(session)

    refused = await client.patch(
        f"{API}/posts/{seeded.post_id}",
        json={"visibility": "followers"},
        headers=headers(api_settings, author),
    )
    caption = await client.patch(
        f"{API}/posts/{seeded.post_id}",
        json={"body": "Keşif notum: sabah sisinde bulduk."},
        headers=headers(api_settings, author),
    )

    assert (refused.status_code, refused.json()["code"]) == (422, "visibility_not_editable")
    assert caption.status_code == 200
    assert caption.json()["post"]["body"] == "Keşif notum: sabah sisinde bulduk."
    assert caption.json()["observation"]["id"] == str(seeded.observation_id)


# --- Deleting -------------------------------------------------------------------------------


async def test_deleting_wipes_the_content_and_is_idempotent(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    other = await create_user(session, settings=api_settings.security)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]

    forbidden = await client.delete(f"{API}/posts/{post_id}", headers=headers(api_settings, other))
    first = await client.delete(f"{API}/posts/{post_id}", headers=headers(api_settings, author))
    second = await client.delete(f"{API}/posts/{post_id}", headers=headers(api_settings, author))

    assert (forbidden.status_code, forbidden.json()["code"]) == (404, "post_not_found")
    assert (first.status_code, second.status_code) == (204, 204)
    stored = await _post(session, post_id)
    assert stored.deleted_at is not None
    assert stored.body == ""
    assert stored.revision == 1
    assert await _post_count(session, author) == 0
    changes = [event["change"] for event in await events_of(session, "post.state_changed")]
    assert changes == ["published", "deleted"]
    assert (await _get(client, api_settings, post_id, author)).status_code == 404


async def test_a_reported_post_keeps_its_content_until_released(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    reporter = await create_user(session, settings=api_settings.security)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    await create_report(
        session,
        target_type=ReportTargetType.POST,
        target_id=uuid.UUID(post_id),
        reporter_id=reporter.id,
        target_owner_id=author.id,
    )

    response = await client.delete(f"{API}/posts/{post_id}", headers=headers(api_settings, author))

    assert response.status_code == 204
    stored = await _post(session, post_id)
    assert (stored.deleted_at is not None, stored.body) == (True, NOTE_TEXT)
    await service.release_deleted_post(session, uuid.UUID(post_id))
    await session.commit()
    assert (await _post(session, post_id)).body == ""


# --- A user's posts -------------------------------------------------------------------------


async def test_a_users_posts_are_listed_newest_first_with_a_stable_cursor(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    viewer = await create_user(session, settings=api_settings.security)
    created = [
        (await create_note(client, api_settings, author, body=f"Gözlem notu {name}"))["post"]["id"]
        for name in ("bir", "iki", "üç", "dört", "beş")
    ]
    hidden = (await create_note(client, api_settings, author, visibility="followers"))["post"]["id"]

    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor is not None:
            params["cursor"] = cursor
        page = await client.get(
            f"{API}/users/{author.id}/posts", params=params, headers=headers(api_settings, viewer)
        )
        assert page.status_code == 200, page.text
        seen.extend(item["post"]["id"] for item in page.json()["items"])
        cursor = page.json()["next_cursor"]
        if cursor is None:
            break

    assert seen == created[::-1]
    own = await client.get(f"{API}/users/{author.id}/posts", headers=headers(api_settings, author))
    assert own.json()["items"][0]["post"]["id"] == hidden
    notes = await client.get(
        f"{API}/users/{author.id}/posts",
        params={"kind": "photo"},
        headers=headers(api_settings, viewer),
    )
    assert notes.json()["items"] == []
    tampered = await client.get(
        f"{API}/users/{author.id}/posts", params={"cursor": "abc.def"}, headers={}
    )
    assert tampered.json()["code"] == "invalid_cursor"


async def test_a_users_post_list_is_gated_by_the_profile(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    viewer = await create_user(session, settings=api_settings.security)
    await create_note(client, api_settings, author)
    await set_user_settings(session, author.id, profile_visibility=ProfileVisibility.FOLLOWERS)

    stranger = await client.get(
        f"{API}/users/{author.id}/posts", headers=headers(api_settings, viewer)
    )
    unknown = await client.get(f"{API}/users/{uuid.uuid4()}/posts")

    assert (stranger.status_code, stranger.json()["code"]) == (404, "user_not_found")
    assert unknown.status_code == 404
