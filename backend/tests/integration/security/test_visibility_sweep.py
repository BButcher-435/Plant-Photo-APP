"""Blocks and private profiles over every read of the OpenAPI document.

User A owns a verified public observation with its journal entry, shares it
as an observation post, comments on it, holds a badge and has sent a text and
an observation card to three users. Then every ``GET`` operation of the
document is called with every path parameter filled with A's ids by

* ``blocked``: a user A has blocked;
* ``blocker``: a user who has blocked A;
* ``non_follower``: a user who does not follow A, after A's profile became
  private.

Each had saved A's post while it was visible and holds a notification A
caused. Blocking hides the profile, the user's lists, posts, comments, saved
items, journal, badges and follows in both directions (404 or skipped), the
notifications A caused and A's observation cards (``unavailable``); the
conversation and its messages stay, without the counterpart (docs/api.md
15.4, 8, 17). A private profile shows only its header (``content_visible =
false``) and stays a conversation counterpart; its public observations stay
readable as unattributed records (5.3, 15.1, 17).

So a read naming one of A's objects in its path answers 403/404, and every
other answer shows none of A's ids, except the exposures pinned in
:data:`ALLOWED`. A ``stranger`` with the profile still public is the control:
the reads of :data:`MUST_SHOW` show A's ids to them.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final

import h3
import httpx
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION
from app.modules.agenda import service as agenda_service
from app.modules.auth.models import UserProfile
from app.modules.messages.enums import MessageKind, SyncEventKind
from app.modules.notifications.enums import NotificationKind
from app.modules.observations import service as observations_service
from app.modules.settings.enums import ProfileVisibility
from app.modules.social.enums import PostKind
from tests.factories.agenda import create_verified_observation
from tests.factories.auth import auth_headers, create_user
from tests.factories.badges import award_badge, default_badge_id
from tests.factories.messages import (
    add_message,
    add_sync_event,
    create_conversation,
    set_participant,
)
from tests.factories.notifications import create_notification
from tests.factories.observations import SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.settings import set_user_settings
from tests.factories.social import block, bookmark, create_comment, create_post
from tests.factories.species import create_species
from tests.integration.security.matrix import Operation, app_operations, call, report

API: Final = "/api/v1"
HIDDEN_STATUSES: Final = frozenset({403, 404})
# Path parameters that name one of A's objects.
OWNED_PARAMETERS: Final = frozenset({"user_id", "observation_id", "post_id", "comment_id"})
BBOX: Final = (
    f"{SPIL_LONGITUDE - 0.05},{SPIL_LATITUDE - 0.05},{SPIL_LONGITUDE + 0.05},{SPIL_LATITUDE + 0.05}"
)
NEAR_CELL: Final = h3.latlng_to_cell(SPIL_LATITUDE, SPIL_LONGITUDE, MAX_SENSITIVE_H3_RESOLUTION)

# "<caller> <operation>" -> the names of A's ids it shows, by design.
ALLOWED: Final[Mapping[str, frozenset[str]]] = {
    # The caller's own block list names the user they blocked (15.4).
    f"blocker GET {API}/me/blocks": frozenset({"user_id"}),
    # A private profile's header stays visible, with content_visible = false (15.1).
    f"non_follower GET {API}/users/{{user_id}}": frozenset({"user_id"}),
    f"non_follower GET {API}/users/lookup": frozenset({"user_id"}),
    # A private profile's public observation is an unattributed record (5.3),
    # also as a message card (17: the observer only when the profile is open).
    f"non_follower GET {API}/observations/{{observation_id}}": frozenset({"observation_id"}),
    f"non_follower GET {API}/species/{{species_id}}/observations": frozenset({"observation_id"}),
    f"non_follower GET {API}/messages/conversations/{{conversation_id}}/messages": frozenset(
        {"observation_id"}
    ),
    f"non_follower GET {API}/messages/sync": frozenset({"observation_id"}),
    # A private profile stays a counterpart and a notification actor; only an
    # inactive, anonymised or block-related one is null (8, 17).
    f"non_follower GET {API}/messages/conversations": frozenset({"user_id", "observation_id"}),
    f"non_follower GET {API}/messages/conversations/{{conversation_id}}": frozenset(
        {"user_id", "observation_id"}
    ),
    f"non_follower GET {API}/notifications": frozenset({"user_id"}),
}

# The control: with the profile public and no block, these reads show A's ids.
MUST_SHOW: Final[Mapping[str, str]] = {
    f"GET {API}/users/{{user_id}}": "user_id",
    f"GET {API}/users/lookup": "user_id",
    f"GET {API}/observations/{{observation_id}}": "user_id",
    f"GET {API}/species/{{species_id}}/observations": "observation_id",
    f"GET {API}/posts/{{post_id}}": "post_id",
    f"GET {API}/posts/{{post_id}}/comments": "comment_id",
    f"GET {API}/users/{{user_id}}/posts": "post_id",
    f"GET {API}/users/{{user_id}}/journal": "observation_id",
    f"GET {API}/users/{{user_id}}/badges": "award_id",
}


@dataclass(slots=True)
class World:
    # A's objects, by path parameter name (award_id appears in no path).
    ids: dict[str, uuid.UUID]
    # Catalogue ids the paths also need.
    catalogue: dict[str, uuid.UUID]
    username: str
    callers: dict[str, dict[str, str]] = field(default_factory=dict)
    # Each caller's conversation with A and the card A sent there.
    conversations: dict[str, uuid.UUID] = field(default_factory=dict)
    cards: dict[str, uuid.UUID] = field(default_factory=dict)
    # Each caller's sync cursor from before A's messages.
    sync_cursors: dict[str, str] = field(default_factory=dict)


async def _sync_cursor(client: httpx.AsyncClient, headers: Mapping[str, str]) -> str:
    response = await client.get(f"{API}/messages/sync", headers=dict(headers))
    assert response.status_code == 200, response.text
    cursor: str = response.json()["cursor"]
    return cursor


async def _write_to(
    session: AsyncSession, owner_id: uuid.UUID, other_id: uuid.UUID, observation_id: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID]:
    """A conversation where A sent a text and an observation card to ``other``
    (both in ``other``'s sync log): ``(conversation id, card message id)``."""
    conversation = await create_conversation(session, owner_id, other_id, commit=False)
    card = uuid.uuid4()
    for kind, body, observation in (
        (MessageKind.TEXT, "Bak ne buldum", None),
        (MessageKind.OBSERVATION_CARD, None, observation_id),
    ):
        message = await add_message(
            session,
            conversation.id,
            owner_id,
            kind=kind,
            body=body,
            observation_id=observation,
            commit=False,
        )
        await add_sync_event(
            session,
            other_id,
            kind=SyncEventKind.MESSAGE,
            conversation_id=conversation.id,
            message_id=message.id,
            commit=False,
        )
        card = message.id
    # The conversation is in the other user's inbox.
    await set_participant(
        session, conversation.id, other_id, last_message_at=datetime.now(UTC), commit=False
    )
    return conversation.id, card


async def _world(client: httpx.AsyncClient, session: AsyncSession, settings: Settings) -> World:
    owner = await create_user(session)
    others = {name: await create_user(session) for name in ("blocked", "blocker", "non_follower")}
    stranger = await create_user(session)
    species = await create_species(session, category_code="flower")
    observation = await create_verified_observation(
        session,
        user_id=owner.id,
        species_id=species.id,
        visibility=ContentVisibility.PUBLIC,
        latitude=SPIL_LATITUDE,
        longitude=SPIL_LONGITUDE,
        category_code="flower",
    )
    facts = await observations_service.lock_projection_facts(session, observation.id)
    assert facts is not None
    await agenda_service.record_verified(session, facts)
    post = await create_post(
        session,
        author_id=owner.id,
        kind=PostKind.OBSERVATION,
        body=None,
        observation_id=observation.id,
    )
    comment = await create_comment(session, post_id=post.id, author_id=owner.id)
    badge_id = default_badge_id("first_discovery")
    award = await award_badge(session, user_id=owner.id, badge_id=badge_id)
    world = World(
        ids={
            "user_id": owner.id,
            "observation_id": observation.id,
            "post_id": post.id,
            "comment_id": comment.id,
            "award_id": award.id,
        },
        catalogue={"species_id": species.id, "badge_id": badge_id},
        username=str(
            await session.scalar(
                sa.select(UserProfile.username).where(UserProfile.user_id == owner.id)
            )
        ),
        callers={
            "stranger": auth_headers(settings, stranger),
            **{name: auth_headers(settings, user) for name, user in others.items()},
        },
    )
    for name, user in others.items():
        world.sync_cursors[name] = await _sync_cursor(client, world.callers[name])
        await bookmark(session, user.id, post.id, commit=False)
        # A liked the caller's own post.
        own_post = await create_post(session, author_id=user.id, commit=False)
        await create_notification(
            session,
            user_id=user.id,
            kind=NotificationKind.POST_LIKED,
            payload={"post_id": str(own_post.id)},
            actor_id=owner.id,
            commit=False,
        )
        world.conversations[name], world.cards[name] = await _write_to(
            session, owner.id, user.id, observation.id
        )
    await block(session, owner.id, others["blocked"].id, commit=False)
    await block(session, others["blocker"].id, owner.id, commit=False)
    await session.commit()
    return world


def _query(operation: Operation, world: World, caller: str) -> dict[str, str]:
    params: dict[str, str] = {"limit": "50"}
    if operation.path.startswith(f"{API}/map/"):
        params |= {"bbox": BBOX, "zoom": "13", "near": NEAR_CELL}
    if operation.path == f"{API}/users/lookup":
        params["username"] = world.username
    if operation.path == f"{API}/messages/sync" and caller in world.sync_cursors:
        params["cursor"] = world.sync_cursors[caller]
    return params


@dataclass(frozen=True, slots=True)
class Answer:
    operation: Operation
    response: httpx.Response


async def _sweep(
    client: httpx.AsyncClient, app: FastAPI, world: World, caller: str
) -> dict[str, Answer]:
    """Every read of the document by ``caller``, by operation label."""
    values: dict[str, object] = {**world.ids, **world.catalogue}
    if caller in world.conversations:
        values["conversation_id"] = world.conversations[caller]
    answers: dict[str, Answer] = {}
    for operation in app_operations(app):
        if operation.method == "get":
            response = await call(
                client,
                operation,
                headers=world.callers[caller],
                values=values,
                params=_query(operation, world, caller),
            )
            answers[operation.label] = Answer(operation, response)
    return answers


def _shown(response: httpx.Response, ids: Mapping[str, uuid.UUID]) -> set[str]:
    """The names of A's ids that appear in ``response``'s body."""
    return {name for name, value in ids.items() if str(value) in response.text}


def _failures(caller: str, answers: Mapping[str, Answer], world: World) -> list[str]:
    failures: list[str] = []
    for label, answer in answers.items():
        operation, response = answer.operation, answer.response
        key = f"{caller} {label}"
        allowed = ALLOWED.get(key, frozenset())
        names_a_object = bool(OWNED_PARAMETERS & set(operation.parameters))
        if response.status_code == 200:
            if names_a_object and not allowed:
                failures.append(f"{key}: 200 for one of A's objects")
            extra = _shown(response, world.ids) - allowed
            if extra:
                failures.append(f"{key}: shows {sorted(extra)}")
        elif response.status_code not in HIDDEN_STATUSES:
            failures.append(f"{key}: {response.status_code} {response.text[:160]}")
    return failures


async def test_blocks_hide_the_user_everywhere_in_both_directions(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    world = await _world(client, session, api_settings)

    control = await _sweep(client, app, world, "stranger")
    missing = [
        f"{label}: {control[label].response.status_code} {control[label].response.text[:120]}"
        for label, name in MUST_SHOW.items()
        if name not in _shown(control[label].response, world.ids)
        or control[label].response.status_code != 200
    ]
    assert not missing, missing

    failures: list[str] = []
    for caller in ("blocked", "blocker"):
        answers = await _sweep(client, app, world, caller)
        failures.extend(_failures(caller, answers, world))
        # The history stays: the card message is read, without its observation.
        for label in (
            f"GET {API}/messages/conversations/{{conversation_id}}/messages",
            f"GET {API}/messages/sync",
        ):
            response = answers[label].response
            assert response.status_code == 200, (caller, label)
            assert str(world.cards[caller]) in response.text, (caller, label)
    report(failures)


async def test_a_private_profile_shows_only_its_header_to_a_non_follower(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    world = await _world(client, session, api_settings)
    await set_user_settings(
        session, world.ids["user_id"], profile_visibility=ProfileVisibility.PRIVATE
    )

    answers = await _sweep(client, app, world, "non_follower")

    report(_failures("non_follower", answers, world))
    assert answers[f"GET {API}/users/{{user_id}}"].response.json()["content_visible"] is False
    # Every pinned exposure is really exercised.
    for key, names in ALLOWED.items():
        caller, label = key.split(" ", 1)
        if caller == "non_follower":
            assert answers[label].response.status_code == 200, key
            assert _shown(answers[label].response, world.ids) == names, key
