"""The built-in moderation rules are wired by default (contract 7.1.5, 15.3): every surface
applies its policy to real texts."""

# Turkish test texts: the dotless i is a real letter.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import User
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.observations.models import Observation
from app.modules.settings.enums import MessagePermission
from app.modules.social.enums import ReportSource, ReportTargetType
from tests.factories.auth import DEFAULT_PASSWORD, unique_email, unique_username
from tests.factories.media import create_uploaded_media
from tests.factories.observations import submission_body
from tests.factories.settings import set_user_settings
from tests.integration.moderation.helpers import (
    API,
    ActorFactory,
    note,
    open_reports,
)

pytestmark = pytest.mark.usefixtures("counters_consistent")
COORDINATE_NOTE = "38.55120, 27.40130 - kayanın arkasında"
# "CIRCUIF DESTEK" in Latin small capitals.
SMALL_CAPITALS_STAFF = "\u1d04\u026a\u0280\u1d04\u1d1c\u026a\u0493 \u1d05\u1d07s\u1d1b\u1d07\u1d0b"


def _rejection(response: httpx.Response) -> tuple[int, str, str, str]:
    body: dict[str, Any] = response.json()
    return response.status_code, body["code"], body["rule"], body["finding_code"]


async def test_a_note_with_coordinates_is_held_with_a_system_report(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author, stranger = await actors(), await actors()

    response = await client.post(
        f"{API}/posts",
        json={
            "kind": "note",
            "body": "Spil Dağı'nda sabah sisi https://maps.google.com/?q=38.5512,27.4013",
        },
        headers=author.headers,
    )

    assert response.status_code == 201, response.text
    card = response.json()
    assert (card["post"]["status"], card["post"]["moderation_reason"]) == (
        "held",
        "coordinate_disclosure",
    )
    post_id = uuid.UUID(card["post"]["id"])
    (system,) = await open_reports(session, ReportTargetType.POST, post_id)
    assert (system.source, system.rule_name, system.reason, system.priority) == (
        ReportSource.SYSTEM,
        "coordinate_disclosure",
        "sensitive_location",
        0,
    )
    assert system.details == "automatic: coordinate_disclosure (coordinate_disclosure)"
    hidden = await client.get(f"{API}/posts/{post_id}", headers=stranger.headers)
    assert hidden.status_code == 404


async def test_a_comment_with_a_listed_term_is_rejected(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author, commenter = await actors(), await actors()
    post = await note(session, author.id)

    response = await client.post(
        f"{API}/posts/{post.id}/comments", json={"body": "Siktir git"}, headers=commenter.headers
    )

    assert _rejection(response) == (422, "content_rejected", "blocked_terms", "blocked_terms")


async def test_a_comment_with_too_many_links_is_rejected(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    author, commenter = await actors(), await actors()
    post = await note(session, author.id)

    response = await client.post(
        f"{API}/posts/{post.id}/comments",
        json={"body": "Bakın https://a.example ve https://b.example"},
        headers=commenter.headers,
    )

    assert _rejection(response) == (422, "content_rejected", "link_limit", "too_many_links")


@pytest.mark.parametrize(
    "names",
    [
        {"display_name": "Circuif Destek"},
        {"username": "circuif_destek"},
        {"username": "Adm1n"},
        {"display_name": "Moderatör Ayşe"},
        # Invisible variation selectors, look-alike letters and the brand inside a word.
        {"display_name": "Circ\ufe00uif Des\ufe00tek"},
        {"display_name": "\u03f2ircuif \u0501estek"},
        {"display_name": SMALL_CAPITALS_STAFF},
        {"username": "CircuifDestek"},
        {"username": "TheCircuifTeam"},
    ],
)
async def test_reserved_names_cannot_register(
    client: httpx.AsyncClient, session: AsyncSession, names: dict[str, str]
) -> None:
    body = {
        "email": unique_email(),
        "password": DEFAULT_PASSWORD,
        "username": unique_username(),
        **names,
    }

    response = await client.post(f"{API}/auth/register", json=body)

    assert _rejection(response) == (422, "content_rejected", "reserved_names", "reserved_name")
    await session.commit()
    assert await session.scalar(sa.select(sa.func.count()).select_from(User)) == 0


@pytest.mark.parametrize(
    "spot",
    [
        COORDINATE_NOTE,
        "38.551\ufe0020, 27.401\ufe0030 kayanın arkasında",
        "Yer: 38.55120 - 27.40130",
        "enlem 38.55120 boylam 27.40130",
        "38 33 04 N 27 24 05 E",
    ],
)
async def test_an_observation_note_with_coordinates_is_rejected(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory, spot: str
) -> None:
    observer = await actors()
    media_id = await create_uploaded_media(
        session, owner_id=observer.id, purpose=MediaPurpose.OBSERVATION
    )

    response = await client.post(
        f"{API}/observations",
        json=submission_body(media_id, note=spot),
        headers=observer.headers,
    )

    assert _rejection(response) == (
        422,
        "content_rejected",
        "coordinate_disclosure",
        "coordinate_disclosure",
    )
    await session.commit()
    assert await session.scalar(sa.select(sa.func.count()).select_from(Observation)) == 0
    status = await session.scalar(sa.select(MediaAsset.status).where(MediaAsset.id == media_id))
    assert status is MediaStatus.UPLOADED


@pytest.mark.parametrize(
    "display_name", ["\u0251dmin", "\ua731upport", "\u0391D\u039c\u0399\u039d"]
)
async def test_a_look_alike_staff_name_cannot_be_set_on_the_profile(
    client: httpx.AsyncClient, actors: ActorFactory, display_name: str
) -> None:
    user = await actors()

    response = await client.patch(
        f"{API}/account/profile", json={"display_name": display_name}, headers=user.headers
    )

    assert _rejection(response) == (422, "content_rejected", "reserved_names", "reserved_name")


async def test_a_bio_with_coordinates_is_rejected(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    user = await actors()

    response = await client.patch(
        f"{API}/account/profile", json={"bio": COORDINATE_NOTE}, headers=user.headers
    )

    assert _rejection(response) == (
        422,
        "content_rejected",
        "coordinate_disclosure",
        "coordinate_disclosure",
    )


async def test_direct_messages_reject_listed_terms_but_carry_coordinates(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    sender, recipient = await actors(), await actors()
    for user in (sender, recipient):
        await set_user_settings(session, user.id, messages_from=MessagePermission.EVERYONE)
    opened = await client.post(
        f"{API}/messages/conversations",
        json={"user_id": str(recipient.id)},
        headers=sender.headers,
    )
    assert opened.status_code == 201, opened.text
    url = f"{API}/messages/conversations/{opened.json()['id']}/messages"

    abusive = await client.post(
        url,
        json={"client_message_id": str(uuid.uuid4()), "kind": "text", "body": "orospu"},
        headers=sender.headers,
    )
    private_spot = await client.post(
        url,
        json={"client_message_id": str(uuid.uuid4()), "kind": "text", "body": COORDINATE_NOTE},
        headers=sender.headers,
    )

    assert _rejection(abusive) == (422, "content_rejected", "blocked_terms", "blocked_terms")
    assert private_spot.status_code == 201, private_spot.text
