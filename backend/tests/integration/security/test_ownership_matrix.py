"""Ownership (IDOR) over every operation with an object id in its path, and over
ids carried in request bodies.

User A owns one object of every kind a user can own; user B, a stranger to A
(no follow, no block, no conversation with A), calls every operation of the
OpenAPI document whose path names such an object, with A's ids:

* *hidden* objects (a private observation, a followers-only post and a
  comment under it, A's conversation with C and A's message in it, A's
  notification, support ticket and saved item, a draft contest) answer 403 or
  404 to every method;
* *visible* objects (A's public observation, public post and a comment under
  it) may be read but answer 403 or 404 to every change.

Nothing B sends changes a single row: every application table is
fingerprinted before and after the sweep. Ids in bodies (A's uploads as B's
observation, post, message photo or avatar, A's private observation as B's
message card, A's comment as the parent of B's reply elsewhere) are refused
with their documented problem, and the upload stays A's.

Operations under ``/admin`` and ``/review`` are role gated
(``test_role_matrix.py``); operations that only name a user (follow, block,
profile reads) act on the caller's own relation or are public profile reads
(privacy 7.7, ``test_privacy_sweep.py``); species, announcements and events
have no owner.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Final

import httpx
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.model_registry import metadata
from app.modules.contests.enums import ContestStatus
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.messages.enums import MessageKind
from app.modules.observations.enums import ObservationStatus
from tests.factories.auth import auth_headers, create_user
from tests.factories.contests import create_contest
from tests.factories.media import insert_media_asset
from tests.factories.messages import add_message, create_conversation
from tests.factories.notifications import create_notification
from tests.factories.observations import create_observation
from tests.factories.settings import create_ticket
from tests.factories.social import bookmark_species, create_comment, create_post
from tests.factories.species import create_species
from tests.integration.conftest import TRUNCATED_TABLES
from tests.integration.security.matrix import Operation, app_operations, call, report

API: Final = "/api/v1"
ROLE_GATED_PREFIXES: Final = (f"{API}/admin/", f"{API}/review/")
# Path parameters that name an object a user owns (or a draft nobody may see).
OWNED_PARAMETERS: Final = frozenset(
    {
        "observation_id",
        "post_id",
        "comment_id",
        "conversation_id",
        "message_id",
        "notification_id",
        "ticket_id",
        "bookmark_id",
        "slug",
    }
)
REFUSED: Final = frozenset({403, 404})
# Removing the caller's own like or bookmark answers 204 for any post (api.md 14.4:
# "her zaman"); the table fingerprints prove nothing of A's changes.
OWN_RELATION_REMOVALS: Final = frozenset(
    {f"DELETE {API}/posts/{{post_id}}/like", f"DELETE {API}/posts/{{post_id}}/bookmark"}
)
# Valid bodies, so a refusal is an authorization decision and not a validation error.
BODIES: Final[dict[str, dict[str, Any]]] = {
    f"PATCH {API}/observations/{{observation_id}}": {"visibility": "public"},
    f"PATCH {API}/posts/{{post_id}}": {"body": "Değiştirildi."},
    f"POST {API}/posts/{{post_id}}/comments": {"body": "Güzel."},
    f"PATCH {API}/messages/conversations/{{conversation_id}}": {"is_muted": True},
    f"POST {API}/messages/conversations/{{conversation_id}}/read": {"up_to_seq": 1},
}


@dataclass(frozen=True, slots=True)
class World:
    """A's objects (``hidden`` from B and ``visible`` to B) and B's own ones."""

    owner_headers: dict[str, str]
    stranger_headers: dict[str, str]
    hidden: dict[str, uuid.UUID | str]
    visible: dict[str, uuid.UUID | str]
    stranger_conversation_id: uuid.UUID
    stranger_post_id: uuid.UUID
    owner_media: dict[MediaPurpose, uuid.UUID]


async def _world(session: AsyncSession, settings: Settings) -> World:
    owner = await create_user(session)
    stranger = await create_user(session)
    contact = await create_user(session)
    species = await create_species(session)
    hidden_observation = await create_observation(
        session,
        user_id=owner.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        visibility=ContentVisibility.PRIVATE,
    )
    visible_observation = await create_observation(
        session,
        user_id=owner.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        is_location_sensitive=False,
    )
    hidden_post = await create_post(
        session, author_id=owner.id, visibility=ContentVisibility.FOLLOWERS
    )
    visible_post = await create_post(session, author_id=owner.id)
    hidden_comment = await create_comment(session, post_id=hidden_post.id, author_id=owner.id)
    visible_comment = await create_comment(session, post_id=visible_post.id, author_id=owner.id)
    conversation = await create_conversation(session, owner.id, contact.id)
    message = await add_message(session, conversation.id, owner.id)
    stranger_conversation = await create_conversation(session, stranger.id, contact.id)
    await add_message(session, stranger_conversation.id, contact.id)
    notification = await create_notification(session, user_id=owner.id)
    ticket = await create_ticket(session, user_id=owner.id)
    saved = await bookmark_species(session, owner.id, species.id)
    draft = await create_contest(session, status=ContestStatus.DRAFT)
    stranger_post = await create_post(session, author_id=stranger.id)
    owner_media = {
        purpose: await insert_media_asset(
            session, owner_id=owner.id, purpose=purpose, status=MediaStatus.UPLOADED
        )
        for purpose in (
            MediaPurpose.OBSERVATION,
            MediaPurpose.POST,
            MediaPurpose.MESSAGE,
            MediaPurpose.AVATAR,
        )
    }
    hidden: dict[str, uuid.UUID | str] = {
        "observation_id": hidden_observation.id,
        "post_id": hidden_post.id,
        "comment_id": hidden_comment.id,
        "conversation_id": conversation.id,
        "message_id": message.id,
        "notification_id": notification.id,
        "ticket_id": ticket.id,
        "bookmark_id": saved.id,
        "slug": draft.slug,
    }
    visible: dict[str, uuid.UUID | str] = {
        "observation_id": visible_observation.id,
        "post_id": visible_post.id,
        "comment_id": visible_comment.id,
    }
    return World(
        owner_headers=auth_headers(settings, owner),
        stranger_headers=auth_headers(settings, stranger),
        hidden=hidden,
        visible=visible,
        stranger_conversation_id=stranger_conversation.id,
        stranger_post_id=stranger_post.id,
        owner_media=owner_media,
    )


async def _fingerprints(session: AsyncSession) -> dict[str, list[str]]:
    """Every row of every application table as PostgreSQL row text, sorted."""
    prints: dict[str, list[str]] = {}
    for name in TRUNCATED_TABLES:
        table = metadata.tables[name]
        rows = await session.scalars(sa.select(sa.cast(table.table_valued(), sa.Text)))
        prints[name] = sorted(rows.all())
    await session.commit()
    return prints


def _body(operation: Operation) -> dict[str, Any] | None:
    if operation.label == f"POST {API}/messages/conversations/{{conversation_id}}/messages":
        return {"client_message_id": str(uuid.uuid4()), "kind": "text", "body": "Merhaba"}
    return BODIES.get(operation.label)


def _changes_the_object(operation: Operation, world: World) -> bool:
    """A change of a visible object itself (``PATCH``/``DELETE`` of its own path)."""
    name = operation.parameters[-1] if operation.parameters else ""
    return (
        operation.method in {"patch", "delete"}
        and name in world.visible
        and operation.path.endswith(f"{{{name}}}")
    )


def _owned(app: FastAPI) -> list[Operation]:
    return [
        item
        for item in app_operations(app)
        if not item.path.startswith(ROLE_GATED_PREFIXES) and OWNED_PARAMETERS & set(item.parameters)
    ]


async def test_a_stranger_reaches_no_object_of_another_user_through_its_path(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    world = await _world(session, api_settings)
    operations = _owned(app)
    covered = {name for item in operations for name in item.parameters}
    assert covered >= OWNED_PARAMETERS
    before = await _fingerprints(session)

    failures: list[str] = []
    for operation in operations:
        response = await call(
            client,
            operation,
            headers=world.stranger_headers,
            values=world.hidden,
            body=_body(operation),
        )
        allowed = REFUSED | ({204} if operation.label in OWN_RELATION_REMOVALS else set())
        if response.status_code not in allowed:
            failures.append(
                f"hidden {operation.label}: {response.status_code} {response.text[:160]}"
            )
        if not _changes_the_object(operation, world):
            continue
        response = await call(
            client,
            operation,
            headers=world.stranger_headers,
            values=world.visible,
            body=_body(operation),
        )
        if response.status_code not in REFUSED:
            failures.append(
                f"visible {operation.label}: {response.status_code} {response.text[:160]}"
            )
    report(failures)

    after = await _fingerprints(session)
    changed = sorted(table for table in before if before[table] != after[table])
    assert not changed, f"the stranger's requests changed rows of {changed}"
    # The owner still reaches every object of the sweep (the ids are real).
    for path in (
        f"{API}/observations/{world.hidden['observation_id']}",
        f"{API}/posts/{world.hidden['post_id']}",
        f"{API}/messages/conversations/{world.hidden['conversation_id']}",
        f"{API}/support/tickets/{world.hidden['ticket_id']}",
    ):
        assert (await client.get(path, headers=world.owner_headers)).status_code == 200, path


async def test_a_message_id_of_another_conversation_is_not_found_in_the_callers_own(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    world = await _world(session, api_settings)
    path = (
        f"{API}/messages/conversations/{world.stranger_conversation_id}"
        f"/messages/{world.hidden['message_id']}"
    )

    for method in ("GET", "DELETE"):
        response = await client.request(method, path, headers=world.stranger_headers)
        assert response.status_code == 404, (method, response.text)


async def _refused(response: httpx.Response, statuses: frozenset[int], what: str) -> dict[str, Any]:
    assert response.status_code in statuses, (what, response.status_code, response.text)
    body: dict[str, Any] = response.json()
    assert body.get("code") not in {"request_validation_failed", None}, (what, body)
    return body


async def test_ids_of_another_users_uploads_and_objects_in_bodies_are_refused(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    world = await _world(session, api_settings)
    headers = world.stranger_headers
    media = world.owner_media
    refused = frozenset({403, 404, 409, 422})
    before = await _fingerprints(session)

    observation = {
        "media_id": str(media[MediaPurpose.OBSERVATION]),
        "latitude": 38.5,
        "longitude": 27.5,
        "location_source": "device_gps",
        "observed_at": "2026-04-12T09:30:00+00:00",
    }
    await _refused(
        await client.post(f"{API}/observations", json=observation, headers=headers),
        refused,
        "observation upload",
    )
    post = {"kind": "photo", "body": "Bahar", "media_ids": [str(media[MediaPurpose.POST])]}
    await _refused(
        await client.post(f"{API}/posts", json=post, headers=headers), refused, "post photo"
    )
    messages = f"{API}/messages/conversations/{world.stranger_conversation_id}/messages"
    image = {
        "client_message_id": str(uuid.uuid4()),
        "kind": MessageKind.IMAGE.value,
        "media_id": str(media[MediaPurpose.MESSAGE]),
    }
    await _refused(await client.post(messages, json=image, headers=headers), refused, "dm photo")
    card = {
        "client_message_id": str(uuid.uuid4()),
        "kind": MessageKind.OBSERVATION_CARD.value,
        "observation_id": str(world.hidden["observation_id"]),
    }
    await _refused(await client.post(messages, json=card, headers=headers), refused, "dm card")
    avatar = {"media_id": str(media[MediaPurpose.AVATAR])}
    await _refused(
        await client.put(f"{API}/account/avatar", json=avatar, headers=headers),
        refused,
        "avatar",
    )
    reply = {"body": "Bence de.", "parent_id": str(world.visible["comment_id"])}
    await _refused(
        await client.post(
            f"{API}/posts/{world.stranger_post_id}/comments", json=reply, headers=headers
        ),
        refused,
        "reply parent",
    )
    hidden_post = {
        "target_type": "post",
        "target_id": str(world.hidden["post_id"]),
        "reason": "spam",
    }
    await _refused(
        await client.post(f"{API}/reports", json=hidden_post, headers=headers),
        frozenset({404}),
        "report of a hidden post",
    )

    after = await _fingerprints(session)
    changed = sorted(table for table in before if before[table] != after[table])
    assert not changed, f"refused requests changed rows of {changed}"
    owners = set(
        (
            await session.scalars(
                sa.select(MediaAsset.owner_id).where(MediaAsset.id.in_(list(media.values())))
            )
        ).all()
    )
    assert len(owners) == 1


async def test_no_read_without_an_id_shows_a_stranger_another_users_hidden_objects(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    """The caller's own lists (``/me/*``, ``mine``, inbox, notifications, saved,
    tickets, sync) and the public lists never name A's hidden objects to B."""
    world = await _world(session, api_settings)
    hidden = {name: str(value) for name, value in world.hidden.items()}
    reads = [
        item
        for item in app_operations(app)
        if item.method == "get"
        and not item.parameters
        and not item.path.startswith(ROLE_GATED_PREFIXES)
    ]
    failures: list[str] = []
    answered = 0
    for operation in reads:
        response = await call(client, operation, headers=world.stranger_headers)
        if response.status_code != 200:
            continue
        answered += 1
        failures.extend(
            f"{operation.label}: shows A's {name}"
            for name, value in hidden.items()
            if value in response.text
        )
    report(failures)
    assert answered >= 30
