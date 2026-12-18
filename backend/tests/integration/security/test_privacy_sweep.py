"""Privacy over every read of the OpenAPI document (FOG-6, architecture 7.7).

User A owns a verified observation of a location-sensitive species at a raw
test point (with altitude) with its journal entry, shares it as an
observation post, comments on it and sends it to B as a message card (in B's
inbox and sync log); B reported the observation, the post, the card and A,
and an expert has another sensitive observation of A in the review queue.
Then every ``GET`` operation of the document is called with every path
parameter filled with these ids, by B (an accepted follower, the closest a
stranger to the observation gets), by an anonymous caller, by the expert and
by a moderator (with the observation's report). No answer may reveal the raw
point, the altitude, an EXIF marker, an original upload key or an H3 cell
finer than resolution 6 (``tests/privacy.py``); only the owner's own reads
are exempt. The reads of :data:`MUST_ANSWER` must answer 200 with the
observation in their body, so the sweep really reads it there; the
moderator also reads every other report's detail.

The map and feed projections (filled by consumers) are swept over the seed
world in ``tests/integration/seed/test_seed.py``; here the reads served
from the primary tables are covered, listed from the document.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, Final

import h3
import httpx
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility, LocationVisibility, UserRole
from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION
from app.modules.agenda import service as agenda_service
from app.modules.auth.models import UserProfile
from app.modules.messages.enums import MessageKind, SyncEventKind
from app.modules.observations import service as observations_service
from app.modules.social.enums import PostKind, ReportTargetType
from tests.factories.agenda import create_verified_observation
from tests.factories.auth import auth_headers, create_user
from tests.factories.messages import (
    add_message,
    add_sync_event,
    create_conversation,
    set_participant,
)
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.review import create_review_observation
from tests.factories.social import create_comment, create_post, create_report, follow
from tests.factories.species import create_species
from tests.integration.security.matrix import Operation, app_operations, call, report
from tests.privacy import assert_no_exif_data, assert_no_raw_location, check_test_point

API: Final = "/api/v1"
NEAR_CELL: Final = h3.latlng_to_cell(SPIL_LATITUDE, SPIL_LONGITUDE, MAX_SENSITIVE_H3_RESOLUTION)
BBOX: Final = (
    f"{SPIL_LONGITUDE - 0.05},{SPIL_LATITUDE - 0.05},{SPIL_LONGITUDE + 0.05},{SPIL_LATITUDE + 0.05}"
)


# Reads that show the sensitive observation (or its card) to someone but its
# owner, with the id each body must hold (the expert's is the pending one).
MUST_ANSWER: Final[Mapping[str, str]] = {
    f"follower GET {API}/observations/{{observation_id}}": "observation_id",
    f"anonymous GET {API}/observations/{{observation_id}}": "observation_id",
    f"follower GET {API}/species/{{species_id}}/observations": "observation_id",
    f"follower GET {API}/posts/{{post_id}}": "observation_id",
    f"follower GET {API}/users/{{user_id}}/posts": "observation_id",
    f"follower GET {API}/users/{{user_id}}/journal": "observation_id",
    f"follower GET {API}/messages/conversations": "observation_id",
    f"follower GET {API}/messages/conversations/{{conversation_id}}": "observation_id",
    f"follower GET {API}/messages/conversations/{{conversation_id}}/messages": "observation_id",
    f"follower GET {API}/messages/sync": "observation_id",
    f"expert GET {API}/review/queue": "pending_id",
    f"expert GET {API}/review/observations/{{observation_id}}": "pending_id",
    f"moderator GET {API}/admin/reports": "observation_id",
    f"moderator GET {API}/admin/reports/{{report_id}}": "observation_id",
}


def _fine_cells(value: Any) -> Iterator[str]:
    """Every string of ``value`` that is an H3 cell finer than resolution 6."""
    if isinstance(value, dict):
        for item in value.values():
            yield from _fine_cells(item)
    elif isinstance(value, list):
        for item in value:
            yield from _fine_cells(item)
    elif (
        isinstance(value, str)
        and h3.is_valid_cell(value)
        and h3.get_resolution(value) > MAX_SENSITIVE_H3_RESOLUTION
    ):
        yield value


def _query(operation: Operation, username: str, sync_cursor: str | None) -> dict[str, str]:
    params: dict[str, str] = {"limit": "50"} if operation.method == "get" else {}
    if operation.path.startswith(f"{API}/map/"):
        params |= {"bbox": BBOX, "zoom": "13", "near": NEAR_CELL}
    if operation.path == f"{API}/users/lookup":
        params["username"] = username
    if operation.path == f"{API}/messages/sync" and sync_cursor is not None:
        params["cursor"] = sync_cursor
    return params


async def _world(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    check_test_point(SPIL_LATITUDE, SPIL_LONGITUDE)
    owner = await create_user(session)
    follower = await create_user(session)
    expert = await create_user(session, role=UserRole.EXPERT, specialties=("flower",))
    moderator = await create_user(session, role=UserRole.MODERATOR)
    await follow(session, follower.id, owner.id)
    species = await create_species(session, category_code="flower")
    observation = await create_verified_observation(
        session,
        user_id=owner.id,
        species_id=species.id,
        latitude=SPIL_LATITUDE,
        longitude=SPIL_LONGITUDE,
        altitude_m=SPIL_ALTITUDE_M,
        is_location_sensitive=True,
        requested=LocationVisibility.EXACT,
        category_code="flower",
    )
    facts = await observations_service.lock_projection_facts(session, observation.id)
    assert facts is not None
    await agenda_service.record_verified(session, facts)
    pending = await create_review_observation(
        session, user_id=owner.id, visibility=ContentVisibility.FOLLOWERS
    )
    post = await create_post(
        session,
        author_id=owner.id,
        kind=PostKind.OBSERVATION,
        body=None,
        observation_id=observation.id,
    )
    comment = await create_comment(session, post_id=post.id, author_id=follower.id)
    # The follower's sync cursor from before the card, so /messages/sync returns it.
    bootstrap = await client.get(f"{API}/messages/sync", headers=auth_headers(settings, follower))
    assert bootstrap.status_code == 200, bootstrap.text
    conversation = await create_conversation(session, owner.id, follower.id)
    card = await add_message(
        session,
        conversation.id,
        owner.id,
        kind=MessageKind.OBSERVATION_CARD,
        body=None,
        observation_id=observation.id,
    )
    await add_sync_event(
        session,
        follower.id,
        kind=SyncEventKind.MESSAGE,
        conversation_id=conversation.id,
        message_id=card.id,
    )
    await set_participant(session, conversation.id, follower.id, last_message_at=card.created_at)
    reports = {
        target_type: await create_report(
            session,
            target_type=target_type,
            target_id=target_id,
            reporter_id=follower.id,
            target_owner_id=owner.id,
        )
        for target_type, target_id in (
            (ReportTargetType.OBSERVATION, observation.id),
            (ReportTargetType.POST, post.id),
            (ReportTargetType.MESSAGE, card.id),
            (ReportTargetType.USER, owner.id),
        )
    }
    username = await session.scalar(
        sa.select(UserProfile.username).where(UserProfile.user_id == owner.id)
    )
    await session.commit()
    return {
        "values": {
            "observation_id": observation.id,
            "user_id": owner.id,
            "species_id": species.id,
            "post_id": post.id,
            "comment_id": comment.id,
            "conversation_id": conversation.id,
        },
        "username": username,
        "pending_id": pending.id,
        "sync_cursor": bootstrap.json()["cursor"],
        # The expert reads the observation waiting in their review queue, the
        # moderator the observation's report.
        "caller_values": {
            "expert": {"observation_id": pending.id},
            "moderator": {"report_id": reports[ReportTargetType.OBSERVATION].id},
        },
        "report_ids": [report.id for report in reports.values()],
        "owner": auth_headers(settings, owner),
        "callers": {
            "follower": auth_headers(settings, follower),
            "anonymous": {},
            "expert": auth_headers(settings, expert),
            "moderator": auth_headers(settings, moderator),
        },
    }


def _no_raw_location(body: Any) -> None:
    assert_no_raw_location(
        body, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )


def _problems(body: Any) -> list[str]:
    """What ``body`` reveals: the raw point or altitude, EXIF data, a fine cell."""
    problems: list[str] = []
    for check in (_no_raw_location, assert_no_exif_data):
        try:
            check(body)
        except AssertionError as exc:
            problems.append(str(exc).replace("\n", " "))
    problems.extend(f"cell {cell} finer than resolution 6" for cell in _fine_cells(body))
    return problems


async def test_no_read_reveals_a_sensitive_location_to_anyone_but_the_owner(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    world = await _world(client, session, api_settings)
    values: Mapping[str, object] = world["values"]
    expected = {
        "observation_id": str(values["observation_id"]),
        "pending_id": str(world["pending_id"]),
    }
    reads = [item for item in app_operations(app) if item.method == "get"]
    failures: list[str] = []
    answered: dict[str, httpx.Response] = {}
    for caller, headers in world["callers"].items():
        given = {**values, **world["caller_values"].get(caller, {})}
        cursor = world["sync_cursor"] if caller == "follower" else None
        for operation in reads:
            response = await call(
                client,
                operation,
                headers=headers,
                values=given,
                params=_query(operation, world["username"], cursor),
            )
            if response.status_code != 200:
                continue
            answered[f"{caller} {operation.label}"] = response
            failures.extend(
                f"{caller} {operation.label}: {problem}" for problem in _problems(response.json())
            )
    # Every report's detail, as the moderator sees it.
    for report_id in world["report_ids"]:
        response = await client.get(
            f"{API}/admin/reports/{report_id}", headers=world["callers"]["moderator"]
        )
        assert response.status_code == 200, response.text
        failures.extend(
            f"moderator report {report_id}: {item}" for item in _problems(response.json())
        )
    report(failures)
    # The sweep really read the observation where it is shown.
    unread = sorted(
        label
        for label, name in MUST_ANSWER.items()
        if label not in answered or expected[name] not in answered[label].text
    )
    assert not unread, unread


async def test_the_checks_detect_an_exact_location_where_one_is_shown(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    """Control: an exact, not sensitive observation at the same point shows the
    point, and the checks see it; the sensitive one does not, not even to its owner."""
    world = await _world(client, session, api_settings)
    owner_id = world["values"]["user_id"]
    exact = await create_verified_observation(
        session,
        user_id=owner_id,
        species_id=world["values"]["species_id"],
        latitude=SPIL_LATITUDE,
        longitude=SPIL_LONGITUDE,
        altitude_m=SPIL_ALTITUDE_M,
        is_location_sensitive=False,
        requested=LocationVisibility.EXACT,
    )
    follower = world["callers"]["follower"]

    shown = await client.get(f"{API}/observations/{exact.id}", headers=follower)
    sensitive = f"{API}/observations/{world['values']['observation_id']}"
    own = await client.get(sensitive, headers=world["owner"])

    assert shown.status_code == 200, shown.text
    assert _problems(shown.json())
    assert own.status_code == 200, own.text
    assert not _problems(own.json())
