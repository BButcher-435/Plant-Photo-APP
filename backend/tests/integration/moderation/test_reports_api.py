"""User reports (contract 7.10.2): ``POST /reports`` for every target type, ``GET /me/reports``."""

from __future__ import annotations

import uuid

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.modules.auth.enums import UserStatus
from app.modules.observations.enums import ObservationStatus
from app.modules.social.enums import ReportSource, ReportStatus, ReportTargetType
from app.modules.social.models import ModerationReport
from tests.factories.messages import add_message, create_conversation, set_participant
from tests.factories.observations import create_observation
from tests.factories.social import block
from tests.factories.species import create_species
from tests.integration.moderation.helpers import (
    API,
    HOLD,
    ActorFactory,
    comment,
    follow,
    note,
    problem,
    report,
    reports_of,
)

pytestmark = pytest.mark.usefixtures("counters_consistent")


async def _count_reports(session: AsyncSession) -> int:
    await session.commit()
    count = await session.scalar(sa.select(sa.func.count()).select_from(ModerationReport))
    return int(count or 0)


async def test_a_post_report_is_filed_once_per_reporter(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author, reporter = await actors(), await actors()
    post = await note(session, author.id)

    first = await report(
        client, reporter, "post", post.id, reason="harassment", details="  Hakaret\r\nediyor "
    )
    again = await report(client, reporter, "post", post.id, reason="spam")

    assert first["id"] == again["id"]
    assert first["status"] == "open"
    (stored,) = await reports_of(session, ReportTargetType.POST, post.id)
    assert (stored.reporter_id, stored.target_owner_id) == (reporter.id, author.id)
    assert (stored.source, stored.reason, stored.priority) == (
        ReportSource.USER,
        "harassment",
        1,
    )
    assert stored.details == "Hakaret\nediyor"


async def test_two_reporters_file_two_reports(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author, first, second = await actors(), await actors(), await actors()
    post = await note(session, author.id)

    one = await report(client, first, "post", post.id, reason="sensitive_location")
    two = await report(client, second, "post", post.id, reason="copyright")

    assert one["id"] != two["id"]
    priorities = sorted(row.priority for row in await reports_of(session, "post", post.id))  # type: ignore[arg-type]
    assert priorities == [0, 2]


async def test_own_content_cannot_be_reported(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author = await actors()
    post = await note(session, author.id)
    reply = await comment(session, post, author.id)

    for target_type, target_id in (("post", post.id), ("comment", reply.id), ("user", author.id)):
        response = await client.post(
            f"{API}/reports",
            json={"target_type": target_type, "target_id": str(target_id), "reason": "spam"},
            headers=author.headers,
        )
        assert problem(response) == (422, "cannot_report_own_content")
    assert await _count_reports(session) == 0


async def test_invisible_posts_are_not_found(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author, stranger = await actors(), await actors()
    followers_only = await note(session, author.id, visibility=ContentVisibility.FOLLOWERS)
    held = await note(session, author.id, hold=HOLD)
    removed_later = await note(session, author.id)
    await _delete_post(client, author, removed_later.id)

    for post_id in (followers_only.id, held.id, removed_later.id, uuid.uuid4()):
        response = await client.post(
            f"{API}/reports",
            json={"target_type": "post", "target_id": str(post_id), "reason": "spam"},
            headers=stranger.headers,
        )
        assert problem(response) == (404, "report_target_not_found")


async def _delete_post(client: httpx.AsyncClient, author: object, post_id: uuid.UUID) -> None:
    response = await client.delete(f"{API}/posts/{post_id}", headers=author.headers)  # type: ignore[attr-defined]
    assert response.status_code == 204, response.text


async def test_a_follower_may_report_followers_only_content(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author, follower = await actors(), await actors()
    await follow(session, follower.id, author.id)
    post = await note(session, author.id, visibility=ContentVisibility.FOLLOWERS)

    await report(client, follower, "post", post.id)


async def test_blocks_do_not_prevent_reports_in_either_direction(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author, blocked_reporter, blocking_reporter = await actors(), await actors(), await actors()
    post = await note(session, author.id)
    reply = await comment(session, post, author.id)
    await block(session, author.id, blocked_reporter.id)
    await block(session, blocking_reporter.id, author.id)

    for reporter in (blocked_reporter, blocking_reporter):
        await report(client, reporter, "post", post.id)
        await report(client, reporter, "comment", reply.id)
        await report(client, reporter, "user", author.id)


async def test_comments_and_replies_are_reportable(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author, commenter, reporter = await actors(), await actors(), await actors()
    post = await note(session, author.id)
    top = await comment(session, post, commenter.id)
    reply = await comment(session, post, author.id, parent_id=top.id)
    held = await comment(session, post, commenter.id, hold=HOLD)

    await report(client, reporter, "comment", top.id)
    await report(client, reporter, "comment", reply.id)
    response = await client.post(
        f"{API}/reports",
        json={"target_type": "comment", "target_id": str(held.id), "reason": "spam"},
        headers=reporter.headers,
    )
    assert problem(response) == (404, "report_target_not_found")
    (stored,) = await reports_of(session, ReportTargetType.COMMENT, top.id)
    assert stored.target_owner_id == commenter.id


async def test_accounts_are_reportable_until_they_are_deleted(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    reporter = await actors()
    frozen = await actors(status=UserStatus.FROZEN)
    banned = await actors(status=UserStatus.BANNED)
    deleted = await actors(status=UserStatus.DELETED)

    await report(client, reporter, "user", frozen.id, reason="inappropriate")
    await report(client, reporter, "user", banned.id)
    for user_id in (deleted.id, uuid.uuid4()):
        response = await client.post(
            f"{API}/reports",
            json={"target_type": "user", "target_id": str(user_id), "reason": "spam"},
            headers=reporter.headers,
        )
        assert problem(response) == (404, "report_target_not_found")


async def test_observations_follow_the_read_rule(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    owner, follower, stranger = await actors(), await actors(), await actors()
    await follow(session, follower.id, owner.id)
    species = await create_species(session)

    async def observation(visibility: ContentVisibility, status: ObservationStatus) -> uuid.UUID:
        created = await create_observation(
            session,
            user_id=owner.id,
            status=status,
            species_id=species.id if status is ObservationStatus.VERIFIED else None,
            visibility=visibility,
        )
        return created.id

    public = await observation(ContentVisibility.PUBLIC, ObservationStatus.VERIFIED)
    followers = await observation(ContentVisibility.FOLLOWERS, ObservationStatus.VERIFIED)
    private = await observation(ContentVisibility.PRIVATE, ObservationStatus.VERIFIED)
    pending = await observation(ContentVisibility.PUBLIC, ObservationStatus.PENDING)

    await report(client, stranger, "observation", public, reason="sensitive_location")
    await report(client, follower, "observation", followers)
    for reporter, observation_id in (
        (stranger, followers),
        (stranger, private),
        (follower, private),
        (stranger, pending),
    ):
        response = await client.post(
            f"{API}/reports",
            json={"target_type": "observation", "target_id": str(observation_id), "reason": "spam"},
            headers=reporter.headers,
        )
        assert problem(response) == (404, "report_target_not_found")
    (stored,) = await reports_of(session, ReportTargetType.OBSERVATION, public)
    assert (stored.target_owner_id, stored.priority) == (owner.id, 0)


async def test_messages_are_reportable_by_the_other_participant_only(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    sender, recipient, outsider = await actors(), await actors(), await actors()
    conversation = await create_conversation(session, sender.id, recipient.id)
    cleared = await add_message(session, conversation.id, sender.id, body="Eski mesaj")
    message = await add_message(session, conversation.id, sender.id, body="Seni buldum.")
    deleted = await add_message(session, conversation.id, sender.id, deleted=True)
    later = await add_message(session, conversation.id, sender.id, body="Yeni mesaj")
    await set_participant(
        session,
        conversation.id,
        recipient.id,
        cleared_through_seq=cleared.seq,
        last_read_seq=cleared.seq,
    )

    await report(client, recipient, "message", message.id, reason="harassment")
    await report(client, recipient, "message", later.id)
    for actor, message_id, expected in (
        (sender, message.id, (404, "report_target_not_found")),
        (outsider, message.id, (404, "report_target_not_found")),
        (recipient, deleted.id, (404, "report_target_not_found")),
        (recipient, cleared.id, (404, "report_target_not_found")),
    ):
        response = await client.post(
            f"{API}/reports",
            json={"target_type": "message", "target_id": str(message_id), "reason": "spam"},
            headers=actor.headers,
        )
        assert problem(response) == expected
    (stored,) = await reports_of(session, ReportTargetType.MESSAGE, message.id)
    assert stored.target_owner_id == sender.id


async def test_my_reports_lists_only_the_callers_reports(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author, reporter, other = await actors(), await actors(), await actors()
    posts = [await note(session, author.id) for _ in range(3)]
    filed = [(await report(client, reporter, "post", post.id))["id"] for post in posts]
    await report(client, other, "post", posts[0].id)

    first = await client.get(f"{API}/me/reports", params={"limit": 2}, headers=reporter.headers)
    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-store"
    page = first.json()
    rest = await client.get(
        f"{API}/me/reports", params={"cursor": page["next_cursor"]}, headers=reporter.headers
    )
    items = page["items"] + rest.json()["items"]

    assert [item["id"] for item in items] == list(reversed(filed))
    assert rest.json()["next_cursor"] is None
    assert set(items[0]) == {
        "id",
        "target_type",
        "target_id",
        "reason",
        "status",
        "created_at",
        "handled_at",
    }


async def test_reports_need_a_signed_in_caller(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author = await actors()
    post = await note(session, author.id)

    response = await client.post(
        f"{API}/reports", json={"target_type": "post", "target_id": str(post.id), "reason": "spam"}
    )

    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"
    assert (await client.get(f"{API}/me/reports")).status_code == 401


async def test_the_21st_report_in_an_hour_is_rate_limited(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, reporter = await actors(), await actors()
    posts = [await note(session, author.id) for _ in range(2)]
    limit = api_settings.social.report_limit.limit
    for _ in range(limit):
        await report(client, reporter, "post", posts[0].id)

    response = await client.post(
        f"{API}/reports",
        json={"target_type": "post", "target_id": str(posts[1].id), "reason": "spam"},
        headers=reporter.headers,
    )

    assert limit == 20
    assert problem(response) == (429, "rate_limited")
    assert int(response.headers["retry-after"]) > 0
    assert await reports_of(session, ReportTargetType.POST, posts[1].id) == []
    assert await _count_reports(session) == 1


async def test_invalid_report_bodies_are_rejected(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    reporter = await actors()

    response = await client.post(
        f"{API}/reports",
        json={"target_type": "photo", "target_id": str(uuid.uuid4()), "reason": "spam"},
        headers=reporter.headers,
    )

    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert await _count_reports(session) == 0
    status_values = {status.value for status in ReportStatus}
    assert "open" in status_values
