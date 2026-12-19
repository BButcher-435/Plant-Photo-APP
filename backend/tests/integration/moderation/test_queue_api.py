"""The moderation queue and report details (contract 7.10.3): order, filters, previews,
permissions and privacy."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility, UserRole
from app.modules.media.enums import MediaPurpose
from app.modules.messages.enums import MessageKind
from app.modules.observations.enums import ObservationStatus
from app.modules.social.enums import (
    ModerationAction,
    ReportReason,
    ReportSource,
    ReportStatus,
    ReportTargetType,
)
from tests.factories.media import create_processed_media, image_bytes
from tests.factories.messages import add_message, create_conversation
from tests.factories.observations import (
    SPIL_ALTITUDE_M,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
    create_observation,
)
from tests.factories.social import create_report
from tests.factories.species import create_species
from tests.integration.moderation.helpers import (
    API,
    HOLD,
    ActorFactory,
    comment,
    moderator,
    note,
    problem,
    report,
    resolve,
)
from tests.privacy import assert_no_personal_data, assert_no_raw_location

pytestmark = pytest.mark.usefixtures("counters_consistent")
QUEUE = f"{API}/admin/reports"


async def _queue(client: httpx.AsyncClient, actor: Any, **params: Any) -> dict[str, Any]:
    response = await client.get(QUEUE, params=params, headers=actor.headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body: dict[str, Any] = response.json()
    return body


async def test_the_queue_orders_open_reports_by_priority_then_age(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, reporter = await actors(), await actors(username="bildiren_kisi")
    mod = await moderator(session, api_settings)
    posts = [await note(session, author.id) for _ in range(4)]
    reasons = ["spam", "sensitive_location", "copyright", "harassment"]
    filed = [
        (await report(client, reporter, "post", post.id, reason=reason))["id"]
        for post, reason in zip(posts, reasons, strict=True)
    ]
    held = await note(session, author.id, hold=HOLD)

    first = await _queue(client, mod, limit=3)
    rest = await _queue(client, mod, cursor=first["next_cursor"])
    items = first["items"] + rest["items"]

    system = items[1]
    assert [item["id"] for item in items] == [filed[1], system["id"], filed[3], filed[2], filed[0]]
    assert [item["priority"] for item in items] == [0, 0, 1, 2, 3]
    assert (system["source"], system["rule_name"], system["target_id"]) == (
        "system",
        "test_hold",
        str(held.id),
    )
    assert system["reporter"] is None
    assert system["target_owner"]["id"] == str(author.id)
    item = items[0]
    assert item["reporter"] == {
        "id": str(reporter.id),
        "username": "bildiren_kisi",
        "role": "user",
        "status": "active",
    }
    assert item["open_reports_on_target"] == 1


async def test_queue_filters_and_the_handled_history(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, reporter = await actors(), await actors()
    mod = await moderator(session, api_settings)
    post = await note(session, author.id)
    reply = await comment(session, post, author.id)
    post_report = await report(client, reporter, "post", post.id, reason="spam")
    comment_report = await report(client, reporter, "comment", reply.id, reason="harassment")
    await create_report(
        session,
        target_type=ReportTargetType.USER,
        target_id=author.id,
        reporter_id=reporter.id,
        target_owner_id=author.id,
        status=ReportStatus.DISMISSED,
        handled_by_id=mod.id,
    )
    await resolve(client, mod, comment_report["id"], "dismiss", note="sorun yok")

    by_type = await _queue(client, mod, target_type="post")
    by_reason = await _queue(client, mod, reason="harassment")
    by_source = await _queue(client, mod, source="system")
    handled = await _queue(client, mod, status="dismissed")

    assert [item["id"] for item in by_type["items"]] == [post_report["id"]]
    assert by_reason["items"] == []
    assert by_source["items"] == []
    assert [item["target_type"] for item in handled["items"]] == ["comment", "user"]
    newest = handled["items"][0]
    assert (newest["action"], newest["resolution_note"]) == ("dismiss", "sorun yok")
    assert newest["handled_by"]["id"] == str(mod.id)
    response = await client.get(
        QUEUE,
        params={"status": "open", "cursor": handled.get("next_cursor") or "x.y"},
        headers=mod.headers,
    )
    assert problem(response) == (422, "invalid_cursor")


async def test_users_and_experts_cannot_moderate(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author = await actors()
    post = await note(session, author.id)
    reply = await comment(session, post, author.id)
    for role in (UserRole.USER, UserRole.EXPERT):
        actor = await actors(role=role)
        calls = [
            client.get(QUEUE, headers=actor.headers),
            client.get(f"{QUEUE}/{uuid.uuid4()}", headers=actor.headers),
            client.post(
                f"{QUEUE}/{uuid.uuid4()}/resolve", json={"action": "dismiss"}, headers=actor.headers
            ),
            client.post(f"{API}/admin/posts/{post.id}/remove", headers=actor.headers),
            client.post(f"{API}/admin/posts/{post.id}/restore", headers=actor.headers),
            client.post(f"{API}/admin/comments/{reply.id}/remove", headers=actor.headers),
            client.post(f"{API}/admin/comments/{reply.id}/restore", headers=actor.headers),
            client.post(f"{API}/admin/users/{author.id}/ban", headers=actor.headers),
            client.post(f"{API}/admin/users/{author.id}/unban", headers=actor.headers),
        ]
        for call in calls:
            response = await call
            assert problem(response) == (403, "permission_denied")
            assert response.headers["cache-control"] == "no-store"
    assert (await client.get(QUEUE)).status_code == 401


async def test_an_unknown_report_is_not_found(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    mod = await moderator(session, api_settings)

    detail = await client.get(f"{QUEUE}/{uuid.uuid4()}", headers=mod.headers)
    resolved = await client.post(
        f"{QUEUE}/{uuid.uuid4()}/resolve", json={"action": "dismiss"}, headers=mod.headers
    )

    assert problem(detail) == (404, "report_not_found")
    assert problem(resolved) == (404, "report_not_found")


async def _detail(client: httpx.AsyncClient, actor: Any, report_id: str) -> dict[str, Any]:
    response = await client.get(f"{QUEUE}/{report_id}", headers=actor.headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert_no_raw_location(
        body, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )
    return body


async def test_post_comment_and_user_previews(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author = await actors(display_name="Doğa Gezgini", bio="Kuş gözlemcisi")
    reporter = await actors()
    mod = await moderator(session, api_settings)
    post = await note(session, author.id, body="Bir not")
    reply = await comment(session, post, author.id, body="Bir yorum")

    post_detail = await _detail(
        client, mod, (await report(client, reporter, "post", post.id))["id"]
    )
    comment_detail = await _detail(
        client, mod, (await report(client, reporter, "comment", reply.id))["id"]
    )
    user_detail = await _detail(
        client, mod, (await report(client, reporter, "user", author.id))["id"]
    )

    assert post_detail["target"]["available"] is True
    assert post_detail["target"]["post"] | {"created_at": None} == {
        "id": str(post.id),
        "kind": "note",
        "body": "Bir not",
        "status": "published",
        "visibility": "public",
        "deleted": False,
        "observation_id": None,
        "created_at": None,
        "media": [],
    }
    assert comment_detail["target"]["comment"]["body"] == "Bir yorum"
    user = user_detail["target"]["user"]
    assert (user["display_name"], user["bio"], user["status"]) == (
        "Doğa Gezgini",
        "Kuş gözlemcisi",
        "active",
    )
    assert post_detail["report"]["target_owner"]["id"] == str(author.id)
    for body in (post_detail, comment_detail, user_detail):
        assert_no_personal_data(body, emails=[author.user.email or "", reporter.user.email or ""])


async def test_a_message_preview_shows_only_the_reported_message(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    sender, recipient = await actors(), await actors()
    mod = await moderator(session, api_settings)
    photo = await create_processed_media(
        session,
        owner_id=sender.id,
        purpose=MediaPurpose.MESSAGE,
        data=image_bytes(3, gps=(SPIL_LATITUDE, SPIL_LONGITUDE, SPIL_ALTITUDE_M)),
        settings=api_settings,
        store_exif=False,
        store_embedding=False,
    )
    conversation = await create_conversation(session, sender.id, recipient.id)
    await add_message(session, conversation.id, recipient.id, body="Önceki gizli konuşma")
    reported = await add_message(
        session,
        conversation.id,
        sender.id,
        kind=MessageKind.IMAGE,
        body="Bak buna",
        media_id=photo.media_id,
    )
    await add_message(session, conversation.id, sender.id, body="Sonraki gizli mesaj")

    detail = await _detail(
        client, mod, (await report(client, recipient, "message", reported.id))["id"]
    )

    message = detail["target"]["message"]
    assert (message["id"], message["kind"], message["body"]) == (
        str(reported.id),
        "image",
        "Bak buna",
    )
    assert message["sender"]["id"] == str(sender.id)
    assert message["image"]["display_url"] is not None
    assert message["image"]["expires_at"] is not None
    text = str(detail)
    assert "Önceki gizli konuşma" not in text
    assert "Sonraki gizli mesaj" not in text
    assert "ingested/" not in text and "uploads/" not in text


async def test_an_observation_preview_shows_the_public_location_only(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    owner, reporter = await actors(), await actors()
    mod = await moderator(session, api_settings)
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=owner.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        visibility=ContentVisibility.PUBLIC,
    )

    detail = await _detail(
        client, mod, (await report(client, reporter, "observation", observation.id))["id"]
    )

    preview = detail["target"]["observation"]
    assert (preview["id"], preview["status"], preview["deleted"]) == (
        str(observation.id),
        "verified",
        False,
    )
    assert preview["species"]["id"] == str(species.id)
    assert preview["location"]["visibility"] == "generalized"


async def test_a_vanished_target_is_unavailable(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    reporter = await actors()
    mod = await moderator(session, api_settings)
    gone = uuid.uuid4()
    stored = await create_report(
        session,
        target_type=ReportTargetType.POST,
        target_id=gone,
        reporter_id=reporter.id,
        reason=ReportReason.SPAM,
        source=ReportSource.USER,
        status=ReportStatus.ACTIONED,
        action=ModerationAction.REMOVE_CONTENT,
        handled_by_id=mod.id,
    )

    detail = await _detail(client, mod, str(stored.id))

    assert detail["target"] == {
        "available": False,
        "post": None,
        "comment": None,
        "user": None,
        "observation": None,
        "message": None,
    }
