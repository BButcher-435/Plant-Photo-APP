"""The delivery WebSocket in process (``wsdriver``): handshake, admission, delivery, closes."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import RateLimitRule, Settings
from app.core.redis import redis_manager
from app.core.security import AccessTokenCodec, AccessTokenDenylist
from app.modules.auth.enums import UserStatus
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.integration.messages.conftest import (
    Actor,
    ActorFactory,
    chat,
    issue_token,
    send,
    send_text,
    set_status,
    sync_page,
    with_messages,
)
from tests.integration.messages.wsdriver import WsDriver, ws_connection
from tests.privacy import assert_no_personal_data, assert_no_raw_location

HEARTBEAT = 0.3


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    """Sub-second timings so heartbeats, idle and ack timeouts happen within a test."""
    return with_messages(
        api_settings,
        ws_heartbeat_seconds=HEARTBEAT,
        ws_idle_timeout_seconds=1.2,
        ws_safety_poll_seconds=0.6,
        ws_auth_timeout_seconds=0.5,
        ws_ack_timeout_seconds=1.0,
        ws_send_timeout_seconds=2.0,
    )


async def _closed(driver: WsDriver, within: float = 3.0) -> tuple[int, str]:
    closed = await driver.wait_closed(within)
    return closed.code, closed.reason


def _check_frame(frame: dict[str, Any], *emails: str) -> None:
    assert_no_raw_location(
        frame, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )
    assert_no_personal_data(frame, emails=emails, strings=())


# --- Handshake --------------------------------------------------------------------------------


async def test_without_hello_the_socket_closes_4408(app: FastAPI) -> None:
    async with ws_connection(app) as driver:
        await driver.connect()
        assert driver.accepted
        assert driver.accept_message is not None
        assert driver.accept_message.get("subprotocol") is None
        assert await _closed(driver) == (4408, "auth_timeout")


@pytest.mark.parametrize(
    ("frame", "expected"),
    [
        ({"type": "ping"}, (4400, "malformed_frame")),
        ({"type": "hello"}, (4400, "malformed_frame")),
        ({"type": "hello", "token": "x", "cursor": None, "extra": 1}, (4400, "malformed_frame")),
        ({"type": "hello", "token": "not-a-jwt"}, (4401, "invalid_token")),
    ],
)
async def test_a_bad_hello_closes(
    app: FastAPI, frame: dict[str, Any], expected: tuple[int, str]
) -> None:
    async with ws_connection(app) as driver:
        await driver.connect()
        await driver.send_json(frame)
        assert await _closed(driver) == expected


async def test_binary_malformed_and_oversize_first_frames(app: FastAPI) -> None:
    async with ws_connection(app) as driver:
        await driver.connect()
        await driver.send_bytes(b"\x00\x01")
        assert await _closed(driver) == (1003, "binary_frame")
    async with ws_connection(app) as driver:
        await driver.connect()
        await driver.send_text("{not json")
        assert await _closed(driver) == (4400, "malformed_frame")
    async with ws_connection(app) as driver:
        await driver.connect()
        await driver.send_text('{"type": "hello", "token": "' + "a" * 9000 + '"}')
        assert await _closed(driver) == (1009, "frame_too_large")


async def test_the_query_string_and_headers_carry_no_credentials(
    app: FastAPI, actors: ActorFactory
) -> None:
    ayse = await actors()
    token = ayse.token.encode()
    async with ws_connection(
        app,
        query_string=b"token=" + token,
        headers=[(b"authorization", b"Bearer " + token)],
        subprotocols=[ayse.token],
    ) as driver:
        await driver.connect()
        assert driver.accept_message is not None
        assert driver.accept_message.get("subprotocol") is None
        assert await _closed(driver) == (4408, "auth_timeout")


async def test_expired_and_revoked_tokens_close_4401(
    app: FastAPI, actors: ActorFactory, api_settings: Settings
) -> None:
    ayse = await actors()
    expired = AccessTokenCodec(
        api_settings.security, clock=lambda: datetime.now(UTC) - timedelta(hours=2)
    ).issue(user_id=ayse.id, role=ayse.user.role, token_version=0)
    async with ws_connection(app) as driver:
        await driver.connect()
        await driver.send_json({"type": "hello", "token": expired.token})
        assert await _closed(driver) == (4401, "invalid_token")
    codec = AccessTokenCodec(api_settings.security)
    revoked = codec.issue(user_id=ayse.id, role=ayse.user.role, token_version=0)
    denylist = AccessTokenDenylist(redis_manager.client, key_prefix=redis_manager.key_prefix)
    await denylist.revoke(revoked.jti, revoked.expires_at)
    async with ws_connection(app) as driver:
        await driver.connect()
        await driver.send_json({"type": "hello", "token": revoked.token})
        assert await _closed(driver) == (4401, "token_revoked")


async def test_a_second_hello_and_unknown_frames_close_4400(
    app: FastAPI, actors: ActorFactory
) -> None:
    ayse = await actors()
    async with ws_connection(app) as driver:
        await driver.hello(ayse.token)
        await driver.send_json({"type": "hello", "token": ayse.token})
        assert await _closed(driver) == (4400, "unexpected_frame")
    async with ws_connection(app) as driver:
        await driver.hello(ayse.token)
        await driver.send_json({"type": "subscribe"})
        assert await _closed(driver) == (4400, "malformed_frame")


# --- Admission --------------------------------------------------------------------------------


async def test_per_user_cap_ip_limit_and_flood(
    api_settings: Settings, session: AsyncSession, flush_redis: None
) -> None:
    from tests.factories.auth import create_user  # noqa: PLC0415
    from tests.integration.messages.conftest import running_app  # noqa: PLC0415

    settings = with_messages(
        api_settings,
        ws_max_connections_per_user=2,
        ws_ip_connect_limit=RateLimitRule(limit=4, window_seconds=60),
        ws_frames_per_minute=10,
    )
    async with running_app(settings) as (application, _):
        user = await create_user(session)
        token = issue_token(settings, user)
        first, second = WsDriver(application), WsDriver(application)
        await first.hello(token)
        await second.hello(token)
        third = WsDriver(application)
        await third.connect()
        await third.send_json({"type": "hello", "token": token})
        assert await _closed(third) == (4429, "connection_cap")
        await second.disconnect()
        fourth = WsDriver(application)
        await fourth.hello(token)
        # Four connects from this address used the window: the fifth is refused.
        fifth = WsDriver(application)
        await fifth.connect()
        assert await _closed(fifth) == (4429, "rate_limited")
        other_address = WsDriver(application, client=("198.51.100.7", 40000))
        await other_address.connect()
        assert other_address.accepted
        await other_address.disconnect()
        # Flood: more than ten frames within a minute.
        for _ in range(11):
            await fourth.send_json({"type": "ping"})
        assert await _closed(fourth) == (4429, "flood")
        await first.disconnect()


async def test_the_per_user_connect_limit_counts_across_addresses(
    api_settings: Settings, session: AsyncSession, flush_redis: None
) -> None:
    """``dm-ws-user`` (``messages.ws_connect_limit``) is charged per account after the
    hello, whatever address the sockets come from; another account is not affected."""
    from tests.factories.auth import create_user  # noqa: PLC0415
    from tests.integration.messages.conftest import running_app  # noqa: PLC0415

    settings = with_messages(
        api_settings,
        ws_connect_limit=RateLimitRule(limit=2, window_seconds=60),
        ws_ip_connect_limit=RateLimitRule(limit=100, window_seconds=60),
        ws_max_connections_per_user=5,
    )
    async with running_app(settings) as (application, _):
        user, other = await create_user(session), await create_user(session)
        token = issue_token(settings, user)
        for port in (40001, 40002):
            driver = WsDriver(application, client=(f"198.51.100.{port % 100}", port))
            await driver.hello(token)
            await driver.disconnect()
        third = WsDriver(application, client=("203.0.113.9", 40003))
        await third.connect()
        await third.send_json({"type": "hello", "token": token})
        assert await _closed(third) == (4429, "rate_limited")
        # Another account from the same address still connects.
        bystander = WsDriver(application, client=("203.0.113.9", 40004))
        await bystander.hello(issue_token(settings, other))
        await bystander.disconnect()


async def test_a_process_at_capacity_closes_1013(
    api_settings: Settings, session: AsyncSession, flush_redis: None
) -> None:
    from tests.factories.auth import create_user  # noqa: PLC0415
    from tests.integration.messages.conftest import running_app  # noqa: PLC0415

    settings = with_messages(api_settings, ws_max_connections_per_process=1)
    async with running_app(settings) as (application, _):
        user = await create_user(session)
        first = WsDriver(application)
        await first.hello(issue_token(settings, user))
        second = WsDriver(application)
        await second.connect()
        assert await _closed(second) == (1013, "at_capacity")
        await first.disconnect()


# --- Cursors and delivery ---------------------------------------------------------------------


async def test_invalid_and_expired_hello_cursors(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    import sqlalchemy as sa  # noqa: PLC0415

    from app.modules.messages.models import DmSyncState  # noqa: PLC0415

    ayse, mehmet = await actors(), await actors()
    async with ws_connection(app) as driver:
        await driver.connect()
        await driver.send_json({"type": "hello", "token": ayse.token, "cursor": "abc.def"})
        assert await _closed(driver) == (4422, "invalid_cursor")
    mehmet_cursor = (await sync_page(client, mehmet))["cursor"]
    async with ws_connection(app) as driver:
        await driver.connect()
        await driver.send_json({"type": "hello", "token": ayse.token, "cursor": mehmet_cursor})
        assert await _closed(driver) == (4422, "invalid_cursor")
    conversation_id = await chat(client, session, ayse, mehmet)
    old = (await sync_page(client, ayse))["cursor"]
    await send_text(client, mehmet, conversation_id)
    await session.execute(
        sa.update(DmSyncState).where(DmSyncState.user_id == ayse.id).values(purged_through_seq=1)
    )
    await session.commit()
    async with ws_connection(app) as driver:
        await driver.connect()
        await driver.send_json({"type": "hello", "token": ayse.token, "cursor": old})
        assert await _closed(driver) == (4410, "sync_cursor_expired")


async def test_ready_then_backlog_then_live_delivery(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    cursor = (await sync_page(client, mehmet))["cursor"]
    backlog = [await send_text(client, ayse, conversation_id, f"Eski {i}") for i in range(2)]
    async with ws_connection(app) as driver:
        ready = await driver.hello(mehmet.token, cursor)
        assert ready["cursor"] == cursor
        assert ready["max_unacked"] == 4
        assert ready["heartbeat_seconds"] == HEARTBEAT
        assert ready["unread"] == {"conversations": 1, "messages": 2}
        assert ready["token_expires_at"]
        frame = await driver.events()
        assert [item["message"]["id"] for item in frame["items"]] == [m["id"] for m in backlog]
        started = asyncio.get_running_loop().time()
        live = await send_text(client, ayse, conversation_id, "Simdi")
        frame = await driver.events(within=1.0)
        assert asyncio.get_running_loop().time() - started < 1.0
        assert [item["message"]["id"] for item in frame["items"]] == [live["id"]]
        _check_frame(frame, ayse.user.email or "")


async def test_a_message_sent_right_after_ready_arrives_within_a_second(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    async with ws_connection(app) as driver:
        await driver.hello(mehmet.token)
        sent = await send_text(client, ayse, conversation_id, "Hemen")
        frame = await driver.events(within=1.0)
        assert frame["items"][0]["message"]["id"] == sent["id"]


async def test_socket_items_equal_polling_from_the_same_cursor(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    cursor = (await sync_page(client, mehmet))["cursor"]
    sent = await send_text(client, ayse, conversation_id, "Bir")
    await send_text(client, mehmet, conversation_id, "Iki")
    await client.delete(
        f"/api/v1/messages/conversations/{conversation_id}/messages/{sent['id']}",
        headers=ayse.headers,
    )
    await client.patch(
        f"/api/v1/messages/conversations/{conversation_id}",
        json={"is_muted": True},
        headers=mehmet.headers,
    )
    polled = await sync_page(client, mehmet, cursor)
    async with ws_connection(app) as driver:
        await driver.hello(mehmet.token, cursor)
        frame = await driver.events()

    def stable(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # Presigned URLs carry their signing time; nothing else may differ.
        return [
            {key: value for key, value in item.items() if key != "conversation"} for item in items
        ]

    assert stable(frame["items"]) == stable(polled["items"])
    assert frame["cursor"] == polled["cursor"]


async def test_the_ack_window_holds_back_frames_and_times_out(
    api_settings: Settings, session: AsyncSession, flush_redis: None
) -> None:
    from tests.factories.auth import create_user  # noqa: PLC0415
    from tests.integration.messages.conftest import running_app  # noqa: PLC0415

    settings = with_messages(api_settings, ws_max_unacked_frames=1, ws_batch_size=1)
    async with running_app(settings) as (application, http):
        ayse_user = await create_user(session)
        mehmet_user = await create_user(session)
        ayse = Actor(ayse_user, issue_token(settings, ayse_user))
        mehmet = Actor(mehmet_user, issue_token(settings, mehmet_user))
        conversation_id = await chat(http, session, ayse, mehmet)
        driver = WsDriver(application)
        await driver.hello(mehmet.token)
        for index in range(3):
            await send_text(http, ayse, conversation_id, f"Pencere {index}")
        first = await driver.events(ack=False)
        assert len(first["items"]) == 1
        await driver.no_frame("events", within=0.4)
        await driver.ack(first["cursor"])
        second = await driver.events(ack=False)
        assert second["items"][0]["message"]["seq"] == 2
        # An unknown cursor is not an ack.
        await driver.send_json({"type": "ack", "cursor": first["cursor"] + "x"})
        assert await _closed(driver) == (4422, "invalid_ack")

        stalled = WsDriver(application)
        await stalled.hello(mehmet.token, first["cursor"])
        await stalled.events(ack=False)
        assert await _closed(stalled, within=4.0) == (4408, "ack_timeout")


async def test_heartbeats_and_the_idle_timeout(app: FastAPI, actors: ActorFactory) -> None:
    ayse = await actors()
    async with ws_connection(app) as driver:
        await driver.hello(ayse.token)
        ping = await driver.receive_frame("ping", within=1.0)
        assert isinstance(ping["ts"], float)
        await driver.send_json({"type": "pong", "ts": ping["ts"]})
        await driver.send_json({"type": "ping"})
        assert (await driver.receive_frame("pong"))["type"] == "pong"
        assert await _closed(driver, within=4.0) == (4408, "idle_timeout")


async def _keep_alive(driver: WsDriver, stop: asyncio.Event) -> None:
    while not stop.is_set():
        await driver.send_json({"type": "pong"})
        await asyncio.sleep(HEARTBEAT / 2)


async def test_reauth_replaces_the_token_and_another_user_is_refused(
    app: FastAPI, actors: ActorFactory, api_settings: Settings
) -> None:
    ayse, mehmet = await actors(), await actors()
    async with ws_connection(app) as driver:
        await driver.hello(ayse.token)
        fresh = AccessTokenCodec(api_settings.security).issue(
            user_id=ayse.id, role=ayse.user.role, token_version=0
        )
        await driver.send_json({"type": "reauth", "token": fresh.token})
        reauthed = await driver.receive_frame("reauthed")
        assert reauthed["token_expires_at"]
        await driver.send_json({"type": "reauth", "token": mehmet.token})
        assert await _closed(driver) == (4401, "reauth_user_mismatch")


async def test_an_expired_token_without_reauth_closes_within_a_heartbeat(
    app: FastAPI, actors: ActorFactory, api_settings: Settings
) -> None:
    ayse = await actors()
    ttl = api_settings.security.access_token_ttl_seconds
    # Issued so that it expires in a second (the JWT leeway still accepts it at hello).
    short = AccessTokenCodec(
        api_settings.security, clock=lambda: datetime.now(UTC) - timedelta(seconds=ttl - 1)
    ).issue(user_id=ayse.id, role=ayse.user.role, token_version=0)
    async with ws_connection(app) as driver:
        await driver.hello(short.token)
        stop = asyncio.Event()
        keeper = asyncio.create_task(_keep_alive(driver, stop))
        try:
            expires_in = (short.expires_at - datetime.now(UTC)).total_seconds()
            # Closed at the first heartbeat after the expiry (two heartbeats of slack).
            within = max(expires_in, 0.0) + 2 * HEARTBEAT + 0.2
            assert await _closed(driver, within=within) == (4401, "token_expired")
        finally:
            stop.set()
            await keeper


@pytest.mark.parametrize("change", ["freeze", "token_version", "logout"])
async def test_account_changes_close_the_socket_within_a_heartbeat(
    app: FastAPI,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
    change: str,
) -> None:
    import sqlalchemy as sa  # noqa: PLC0415

    from app.modules.auth.models import User  # noqa: PLC0415
    from app.modules.auth.service import invalidate_auth_state  # noqa: PLC0415

    ayse = await actors()
    codec = AccessTokenCodec(api_settings.security)
    issued = codec.issue(user_id=ayse.id, role=ayse.user.role, token_version=0)
    async with ws_connection(app) as driver:
        await driver.hello(issued.token)
        stop = asyncio.Event()
        keeper = asyncio.create_task(_keep_alive(driver, stop))
        try:
            if change == "freeze":
                await set_status(session, ayse.user, UserStatus.FROZEN)
            elif change == "token_version":
                await session.execute(
                    sa.update(User).where(User.id == ayse.id).values(token_version=1)
                )
                await session.commit()
                await invalidate_auth_state(ayse.id)
            else:
                denylist = AccessTokenDenylist(
                    redis_manager.client, key_prefix=redis_manager.key_prefix
                )
                await denylist.revoke(issued.jti, issued.expires_at)
            # The next heartbeat re-checks the token and the account (two heartbeats of slack).
            assert await _closed(driver, within=2 * HEARTBEAT + 0.2) == (4401, "token_revoked")
        finally:
            stop.set()
            await keeper


async def test_observation_cards_and_photos_in_frames_stay_private(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    from app.modules.media.enums import MediaPurpose  # noqa: PLC0415
    from app.modules.observations.enums import ObservationStatus  # noqa: PLC0415
    from tests.factories.media import create_uploaded_media, image_bytes  # noqa: PLC0415
    from tests.factories.observations import create_observation  # noqa: PLC0415
    from tests.factories.species import create_species  # noqa: PLC0415

    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    species = await create_species(session)
    observation = await create_observation(
        session, user_id=ayse.id, status=ObservationStatus.VERIFIED, species_id=species.id
    )
    media_id = await create_uploaded_media(
        session,
        owner_id=ayse.id,
        purpose=MediaPurpose.MESSAGE,
        data=image_bytes(5, gps=(SPIL_LATITUDE, SPIL_LONGITUDE, SPIL_ALTITUDE_M)),
    )
    async with ws_connection(app) as driver:
        await driver.hello(mehmet.token)
        card = await send(
            client, ayse, conversation_id, kind="observation_card", observation_id=observation.id
        )
        photo = await send(client, ayse, conversation_id, kind="image", media_id=media_id)
        assert card.status_code == 201 and photo.status_code == 201
        seen: list[dict[str, Any]] = []
        while len(seen) < 2:
            frame = await driver.events()
            _check_frame(frame, ayse.user.email or "")
            seen.extend(frame["items"])
        assert {item["message"]["kind"] for item in seen} == {"observation_card", "image"}
        assert all("sender_id" not in item["message"] for item in seen)


async def test_hub_reconnect_after_client_kill_delivers_missed_messages(
    api_settings: Settings,
    session: AsyncSession,
    actors: ActorFactory,
    flush_redis: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A notice published while the hub is disconnected is lost; the hub's reconnect
    (resubscribe, then wake every local listener) delivers the message. The safety poll
    is far above the wait and the reconnect is held until the message was sent, so only
    the reconnect's wake-up can deliver it."""
    from app.modules.messages.realtime import DeliveryHub  # noqa: PLC0415
    from tests.integration.messages.conftest import running_app  # noqa: PLC0415

    settings = with_messages(
        api_settings, ws_safety_poll_seconds=60.0, ws_idle_timeout_seconds=30.0
    )
    ayse, mehmet = await actors(), await actors()
    async with running_app(settings) as (application, http):
        conversation_id = await chat(http, session, ayse, mehmet)
        hub = application.state.dm_hub
        async with ws_connection(application) as driver:
            await driver.hello(mehmet.token)
            old_id = hub.redis_client_id
            assert old_id is not None
            reconnect = asyncio.Event()
            connect = DeliveryHub._connect

            async def held_connect(self: DeliveryHub) -> None:
                await reconnect.wait()
                await connect(self)

            monkeypatch.setattr(DeliveryHub, "_connect", held_connect)
            await redis_manager.client.execute_command("CLIENT", "KILL", "ID", old_id)
            for _ in range(100):
                if hub.redis_client_id is None:
                    break
                await asyncio.sleep(0.02)
            assert hub.redis_client_id is None
            sent = await send_text(http, ayse, conversation_id, "Kopukken")
            # The notice went nowhere: nothing arrives while the hub is down.
            await driver.no_frame("events", within=0.5)
            reconnect.set()
            frame = await driver.events(within=2.0)
            assert frame["items"][0]["message"]["id"] == sent["id"]
            assert hub.redis_client_id not in (None, old_id)


async def test_lifespan_shutdown_closes_sockets_with_1001(
    api_settings: Settings, session: AsyncSession, flush_redis: None
) -> None:
    from tests.factories.auth import create_user  # noqa: PLC0415
    from tests.integration.messages.conftest import running_app  # noqa: PLC0415

    user = await create_user(session)
    async with running_app(api_settings) as (application, _):
        driver = WsDriver(application)
        await driver.hello(issue_token(api_settings, user))
    assert (await driver.wait_closed()).code == 1001


async def test_the_registry_entry_is_released_on_close(
    app: FastAPI, actors: ActorFactory, api_settings: Settings
) -> None:
    ayse = await actors()
    key = f"{api_settings.redis.key_prefix}:dm:ws:{ayse.id}"
    async with ws_connection(app) as driver:
        await driver.hello(ayse.token)
        assert await redis_manager.client.zcard(key) == 1
    for _ in range(20):
        if await redis_manager.client.zcard(key) == 0:
            break
        await asyncio.sleep(0.05)
    assert await redis_manager.client.zcard(key) == 0
