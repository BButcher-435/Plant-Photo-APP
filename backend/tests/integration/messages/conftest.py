"""Fixtures and helpers of the direct-message integration tests.

``actors`` builds users with a signed access token (``Actor``); the helpers
drive the real REST API (``open_conversation``, ``send_text``, ...) so every
test runs the router, the service, the sync log and the renderer together.
``drain`` relays the outbox with the real consumers in process
(``app.workers.inline``), like the seed and the end-to-end helpers.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.security import AccessTokenCodec
from app.core.storage import Bucket, object_storage
from app.main import create_app
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.auth.service import invalidate_auth_state, set_account_status
from app.modules.settings.enums import MessagePermission
from app.workers.inline import consumer_handlers, drain_outbox
from tests.factories.auth import create_user
from tests.factories.settings import set_user_settings

API: str = "/api/v1/messages"


@dataclass(frozen=True, slots=True)
class Actor:
    """A user with a valid access token."""

    user: User
    token: str

    @property
    def id(self) -> uuid.UUID:
        return self.user.id

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


ActorFactory = Callable[..., Awaitable[Actor]]


def issue_token(settings: Settings, user: User) -> str:
    return (
        AccessTokenCodec(settings.security)
        .issue(user_id=user.id, role=user.role, token_version=user.token_version)
        .token
    )


@pytest.fixture
def actors(session: AsyncSession, api_settings: Settings) -> ActorFactory:
    """``await actors(**create_user_options)`` -> an :class:`Actor`."""

    async def make(**options: Any) -> Actor:
        user = await create_user(session, **options)
        return Actor(user=user, token=issue_token(api_settings, user))

    return make


async def open_conversation(
    client: httpx.AsyncClient, actor: Actor, other: Actor | uuid.UUID, *, expect: int | None = None
) -> dict[str, Any]:
    other_id = other.id if isinstance(other, Actor) else other
    response = await client.post(
        f"{API}/conversations", json={"user_id": str(other_id)}, headers=actor.headers
    )
    if expect is not None:
        assert response.status_code == expect, response.text
    else:
        assert response.status_code in {200, 201}, response.text
    body: dict[str, Any] = response.json()
    return body


async def send(
    client: httpx.AsyncClient,
    actor: Actor,
    conversation_id: str | uuid.UUID,
    *,
    kind: str = "text",
    body: str | None = None,
    media_id: uuid.UUID | str | None = None,
    observation_id: uuid.UUID | str | None = None,
    client_message_id: uuid.UUID | None = None,
) -> httpx.Response:
    payload: dict[str, Any] = {
        "client_message_id": str(client_message_id or uuid.uuid4()),
        "kind": kind,
    }
    if body is not None:
        payload["body"] = body
    if media_id is not None:
        payload["media_id"] = str(media_id)
    if observation_id is not None:
        payload["observation_id"] = str(observation_id)
    return await client.post(
        f"{API}/conversations/{conversation_id}/messages", json=payload, headers=actor.headers
    )


async def send_text(
    client: httpx.AsyncClient,
    actor: Actor,
    conversation_id: str | uuid.UUID,
    body: str = "Merhaba, yarin yuruyuse cikalim mi?",
    *,
    client_message_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    response = await send(
        client, actor, conversation_id, body=body, client_message_id=client_message_id
    )
    assert response.status_code == 201, response.text
    message: dict[str, Any] = response.json()
    return message


async def sync_page(
    client: httpx.AsyncClient, actor: Actor, cursor: str | None = None, **params: Any
) -> dict[str, Any]:
    query = dict(params)
    if cursor is not None:
        query["cursor"] = cursor
    response = await client.get(f"{API}/sync", params=query, headers=actor.headers)
    assert response.status_code == 200, response.text
    page: dict[str, Any] = response.json()
    return page


async def conversation(
    client: httpx.AsyncClient, actor: Actor, conversation_id: str | uuid.UUID
) -> dict[str, Any]:
    response = await client.get(f"{API}/conversations/{conversation_id}", headers=actor.headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def history(
    client: httpx.AsyncClient, actor: Actor, conversation_id: str | uuid.UUID, **params: Any
) -> dict[str, Any]:
    response = await client.get(
        f"{API}/conversations/{conversation_id}/messages", params=params, headers=actor.headers
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def set_status(session: AsyncSession, user: User, status: UserStatus) -> None:
    """Change an account status directly (and drop its cached auth state)."""
    await set_account_status(session, user.id, status)
    await session.commit()
    await invalidate_auth_state(user.id)


@pytest.fixture
def drain(api_settings: Settings) -> Callable[[], Awaitable[int]]:
    """Relay the outbox with every real consumer in process; returns rows published."""

    async def run() -> int:
        report = await drain_outbox(
            db.sessionmaker, settings=api_settings, handlers=consumer_handlers(api_settings)
        )
        return report.published

    return run


def with_messages(settings: Settings, **updates: Any) -> Settings:
    """``settings`` with ``messages`` fields replaced (limits, timings)."""
    return settings.model_copy(update={"messages": settings.messages.model_copy(update=updates)})


async def befriend(session: AsyncSession, first: Actor, second: Actor) -> None:
    """Both users accept messages from everyone (the policy is not under test)."""
    for actor in (first, second):
        await set_user_settings(session, actor.id, messages_from=MessagePermission.EVERYONE)


async def chat(
    client: httpx.AsyncClient, session: AsyncSession, first: Actor, second: Actor
) -> str:
    """A conversation both may write in; returns its id."""
    await befriend(session, first, second)
    opened = await open_conversation(client, first, second)
    await open_conversation(client, second, first)
    conversation_id: str = opened["id"]
    return conversation_id


@contextlib.asynccontextmanager
async def running_app(settings: Settings) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """An application with other settings than ``api_settings`` and a client for it.

    For tests that do not use the ``app``/``client`` fixtures (the process-wide
    database, Redis and storage holders belong to one lifespan at a time); the
    test requests ``clean_database`` and ``flush_redis`` (``session`` does the
    former).
    """
    application = create_app(settings)
    async with (
        LifespanManager(application),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://test"
        ) as http,
    ):
        yield application, http


async def bucket_keys(bucket: Bucket, prefix: str = "") -> set[str]:
    """Every object key of ``bucket`` (the session's buckets) under ``prefix``."""
    keys: set[str] = set()
    pages = object_storage.client.get_paginator("list_objects_v2").paginate(
        Bucket=object_storage.bucket_name(bucket), Prefix=prefix
    )
    async for page in pages:
        keys.update(item["Key"] for item in page.get("Contents", []))
    return keys
