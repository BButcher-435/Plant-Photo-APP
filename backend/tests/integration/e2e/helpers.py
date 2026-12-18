"""Drive Circuif like its clients and workers do.

:class:`MobileUser` is an account as the mobile app holds it: it registers
and logs in through ``/api/v1/auth``, requests an upload, POSTs the photo to
the presigned form (the real S3 API, moto or the server named by
``CIRCUIF_TEST_S3_ENDPOINT_URL``) and submits observations.

:class:`Background` plays the workers of scenarios 1-4: it runs the real
outbox relay (:func:`app.events.publisher.relay_once` with the real
:class:`~app.events.publisher.CeleryDispatcher`, publishing to the test
vhost), takes the verify tasks from the broker's ``verification`` queue and
hands their envelopes, exactly as the broker delivered them, to the
verification consumer
(:func:`app.modules.observations.verification.pipeline.handle_observation_submitted`).
Scenario 5 replaces it with a real Celery worker process.

:class:`Platform` bundles what a scenario drives and inspects: the API
client, the background workers, the verification adapters, the committed
test session and the scenario's species.
"""

# Turkish place names: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF003

from __future__ import annotations

import asyncio
import io
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import urlsplit

import h3
import httpx
import pytest
import sqlalchemy as sa
from kombu import Connection
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.storage import Bucket, object_storage
from app.events.models import OutboxEvent
from app.events.publisher import CeleryDispatcher, relay_once
from app.modules.media.models import MediaAsset
from app.modules.media.service import (
    DERIVATIVE_CONTENT_TYPE,
    DISPLAY_VARIANT,
    PRIVATE_CACHE_CONTROL,
    PUBLIC_CACHE_CONTROL,
    THUMBNAIL_VARIANT,
    get_media_brief,
)
from app.modules.observations.enums import StepOutcome
from app.modules.observations.verification.pipeline import (
    HandlingResult,
    VerificationDeps,
    handle_observation_submitted,
)
from app.modules.species.service import SpeciesBrief
from app.workers.celery_app import VERIFY_TASK_NAME
from tests.factories.auth import DEFAULT_PASSWORD, unique_email, unique_username
from tests.factories.media import image_bytes
from tests.factories.observations import (
    SPIL_ALTITUDE_M,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
    submission_body,
)
from tests.factories.verification import ANKARA_POINT
from tests.integration.conftest import UploadToPresigned
from tests.integration.events.helpers import take_messages
from tests.privacy import assert_no_raw_location

API: Final = "/api/v1"
VERIFICATION_QUEUE: Final = "verification"
# How long the broker may take to hand over a task the relay published (it
# is already confirmed when relay_once returns, so this is generous).
DELIVERY_TIMEOUT_SECONDS: Final = 10.0
# How long an empty queue is watched before it counts as empty.
QUIET_PERIOD_SECONDS: Final = 0.5
VARIANTS: Final = (THUMBNAIL_VARIANT, DISPLAY_VARIANT)
PRESIGNED_MARKER: Final = "X-Amz-Signature="


@dataclass(frozen=True, slots=True)
class RawPoint:
    """Where a test photo was taken: the raw GPS fix (never shown to anyone)."""

    latitude: float
    longitude: float
    altitude_m: float

    def assert_not_in(self, document: Any) -> None:
        """Fail if ``document`` (any JSON value) reveals this point, its altitude,
        EXIF or an original upload (:func:`tests.privacy.assert_no_raw_location`)."""
        assert_no_raw_location(
            document, latitude=self.latitude, longitude=self.longitude, altitude_m=self.altitude_m
        )


# --- The scenario data ----------------------------------------------------------------------

# Spil Dağı, Manisa: inside the species' habitat range.
SPIL: Final = RawPoint(SPIL_LATITUDE, SPIL_LONGITUDE, SPIL_ALTITUDE_M)
# Near Ankara, about 450 km outside the range.
assert ANKARA_POINT.altitude_m is not None
ANKARA: Final = RawPoint(ANKARA_POINT.latitude, ANKARA_POINT.longitude, ANKARA_POINT.altitude_m)
RULES: Final = (
    "content_moderation",
    "duplicate_check",
    "visual_recognition",
    "habitat_match",
    "location_consistency",
    "external_reference",
)
SENSITIVE_RESOLUTION: Final = 6
# The trail of an attempt that verified automatically: every rule and the aggregate passed.
ALL_PASSED: Final = [
    (1, seq, name, StepOutcome.PASSED) for seq, name in enumerate((*RULES, "aggregate"))
]


def photo_at(seed: int, point: RawPoint) -> bytes:
    """A distinct JPEG (by seed) whose EXIF GPS block holds ``point``."""
    photo = image_bytes(seed, gps=(point.latitude, point.longitude, point.altitude_m))
    assert has_gps_exif(photo)
    return photo


def only_in(bucket: Bucket) -> dict[str, set[Bucket]]:
    """Every derivative stored in ``bucket`` and nowhere else."""
    return {name: {bucket} for name in VARIANTS}


def anemone_body(media_id: uuid.UUID, species: SpeciesBrief, point: RawPoint) -> dict[str, Any]:
    """The submission of a photo of ``species`` taken at ``point`` in April.

    The observer asks for an exact location; the platform may only hide more.
    """
    return submission_body(
        media_id,
        latitude=point.latitude,
        longitude=point.longitude,
        altitude_m=point.altitude_m,
        category_code="flower",
        suggested_species_id=str(species.id),
        location_visibility="exact",
    )


def generalised_location(point: RawPoint) -> dict[str, Any]:
    """The public representation of a sensitive observation at ``point``: its res-6 cell."""
    cell = h3.latlng_to_cell(point.latitude, point.longitude, SENSITIVE_RESOLUTION)
    latitude, longitude = h3.cell_to_latlng(cell)
    return {
        "visibility": "generalized",
        "latitude": pytest.approx(latitude),
        "longitude": pytest.approx(longitude),
        "public_altitude_m": None,
        "cell": {"h3": cell, "resolution": SENSITIVE_RESOLUTION},
    }


def trail(logs: list[Any]) -> list[tuple[int, int, str, StepOutcome]]:
    return [(log.attempt, log.seq, log.rule_name, log.outcome) for log in logs]


def assert_logs_private(logs: list[Any], point: RawPoint) -> None:
    point.assert_not_in([{"explanation": log.explanation, "details": log.details} for log in logs])


# --- The mobile app -------------------------------------------------------------------------


@dataclass(slots=True)
class MobileUser:
    """An account as the mobile app holds it: its credentials and current tokens."""

    http: httpx.AsyncClient
    email: str
    password: str
    username: str
    user_id: uuid.UUID
    access_token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}"}

    async def login(self) -> dict[str, Any]:
        """``POST /auth/login``; keeps the new access token and returns the account."""
        response = await self.http.post(
            f"{API}/auth/login", json={"email": self.email, "password": self.password}
        )
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        body: dict[str, Any] = response.json()
        self.access_token = body["tokens"]["access_token"]
        return body

    async def me(self) -> httpx.Response:
        return await self.http.get(f"{API}/auth/me", headers=self.headers)

    async def upload_photo(
        self, upload_to_presigned: UploadToPresigned, data: bytes, content_type: str = "image/jpeg"
    ) -> uuid.UUID:
        """Request an observation upload and POST ``data`` to its presigned form."""
        response = await self.http.post(
            f"{API}/media/uploads",
            headers=self.headers,
            json={"purpose": "observation", "content_type": content_type, "byte_size": len(data)},
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["max_bytes"] == len(data)
        await upload_to_presigned(body["upload"], data, content_type)
        return uuid.UUID(body["media_id"])

    async def submit(self, body: Mapping[str, Any]) -> httpx.Response:
        return await self.http.post(f"{API}/observations", headers=self.headers, json=dict(body))

    async def observation(self, observation_id: uuid.UUID) -> httpx.Response:
        return await self.http.get(f"{API}/observations/{observation_id}", headers=self.headers)

    async def mine(self) -> httpx.Response:
        return await self.http.get(f"{API}/observations/mine", headers=self.headers)

    async def delete(self, observation_id: uuid.UUID) -> httpx.Response:
        return await self.http.delete(f"{API}/observations/{observation_id}", headers=self.headers)


async def register_user(
    http: httpx.AsyncClient, *, prefix: str, display_name: str | None = None
) -> MobileUser:
    """Register an account through the API, then log in with it (two requests)."""
    email, username = unique_email(prefix), unique_username(prefix)
    registered = await http.post(
        f"{API}/auth/register",
        json={
            "email": email,
            "password": DEFAULT_PASSWORD,
            "username": username,
            "display_name": display_name,
        },
    )
    assert registered.status_code == 201, registered.text
    account = registered.json()["user"]
    assert account["role"] == "user"
    user = MobileUser(
        http=http,
        email=email,
        password=DEFAULT_PASSWORD,
        username=username,
        user_id=uuid.UUID(account["id"]),
        access_token=registered.json()["tokens"]["access_token"],
    )
    logged_in = await user.login()
    assert logged_in["user"]["id"] == account["id"]
    return user


async def anonymous_get(http: httpx.AsyncClient, path: str) -> httpx.Response:
    return await http.get(f"{API}{path}")


# --- The workers (scenarios 1-4) ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Delivery:
    """A verify task as the broker delivered it."""

    task_id: str
    task_name: str
    envelope: dict[str, Any]


class Background:
    """The outbox relay and the verification consumer, run on demand (see the module docstring)."""

    def __init__(self, settings: Settings, connection: Connection) -> None:
        self._settings = settings
        self._connection = connection

    async def relay(self) -> int:
        """One real relay run; returns the number of outbox rows published."""
        return await relay_once(
            db.sessionmaker,
            CeleryDispatcher(),
            batch_size=self._settings.outbox.relay_batch_size,
            settings=self._settings.outbox,
        )

    async def take_deliveries(self, count: int) -> list[Delivery]:
        """The next ``count`` verify tasks of the ``verification`` queue (acknowledged)."""
        messages = await asyncio.to_thread(
            take_messages, self._connection, VERIFICATION_QUEUE, count, DELIVERY_TIMEOUT_SECONDS
        )
        assert len(messages) == count, f"expected {count} verify tasks, got {len(messages)}"
        deliveries = []
        for message in messages:
            args, kwargs, _embed = message.decode()
            assert args == []
            assert set(kwargs) == {"envelope"}
            deliveries.append(
                Delivery(
                    task_id=message.headers["id"],
                    task_name=message.headers["task"],
                    envelope=kwargs["envelope"],
                )
            )
        return deliveries

    async def assert_no_delivery(self) -> None:
        """The ``verification`` queue stays empty for a short while."""
        messages = await asyncio.to_thread(
            take_messages, self._connection, VERIFICATION_QUEUE, 1, QUIET_PERIOD_SECONDS
        )
        assert messages == [], [message.headers.get("task") for message in messages]

    async def relay_verify_tasks(self, count: int) -> list[Delivery]:
        """Relay (other due rows, e.g. decision events, may be published too) and take
        the ``count`` verify tasks it published; nothing else may be waiting."""
        assert await self.relay() >= count
        deliveries = await self.take_deliveries(count)
        assert {delivery.task_name for delivery in deliveries} == {VERIFY_TASK_NAME}
        await self.assert_no_delivery()
        return deliveries

    @staticmethod
    async def verify(delivery: Delivery, deps: VerificationDeps) -> HandlingResult:
        """Run the verification consumer on a delivery (one attempt)."""
        return await handle_observation_submitted(delivery.envelope, deps=deps)


# --- Reading committed state (server-side assertions) ---------------------------------------


async def outbox_rows(session: AsyncSession, observation_id: uuid.UUID) -> list[OutboxEvent]:
    """The observation's outbox rows in recording order."""
    await session.commit()
    rows = list(
        await session.scalars(
            sa.select(OutboxEvent)
            .where(
                OutboxEvent.aggregate_type == "observation",
                OutboxEvent.aggregate_id == str(observation_id),
            )
            .order_by(OutboxEvent.occurred_at, OutboxEvent.id)
            .execution_options(populate_existing=True)
        )
    )
    await session.commit()
    return rows


async def stored_exif(session: AsyncSession, media_id: uuid.UUID) -> dict[str, Any] | None:
    """The EXIF subset kept in the sensitive ``media_assets.exif`` column."""
    await session.commit()
    exif: dict[str, Any] | None = await session.scalar(
        sa.select(MediaAsset.exif).where(MediaAsset.id == media_id)
    )
    await session.commit()
    return exif


async def derivative_keys(
    session: AsyncSession, media_id: uuid.UUID
) -> dict[str, tuple[Bucket, str]]:
    """``{variant: (bucket, key)}`` of the photo's derivatives (empty until processed)."""
    await session.commit()
    brief = await get_media_brief(session, media_id)
    await session.commit()
    assert brief is not None
    return {name: (location.bucket, location.key) for name, location in brief.variants.items()}


async def derivative_buckets(session: AsyncSession, media_id: uuid.UUID) -> dict[str, set[Bucket]]:
    """Which buckets actually hold each derivative object (both are asked)."""
    found: dict[str, set[Bucket]] = {}
    for name, (_bucket, key) in (await derivative_keys(session, media_id)).items():
        found[name] = {
            bucket for bucket in Bucket if await object_storage.head_object(bucket, key) is not None
        }
    return found


def is_presigned_private_url(url: str) -> bool:
    """A short-lived presigned GET of the private bucket."""
    parts = urlsplit(url)
    return (
        PRESIGNED_MARKER in (parts.query or "")
        and f"/{object_storage.bucket_name(Bucket.ORIGINALS)}/" in parts.path
    )


def is_public_url(url: str) -> bool:
    """An anonymous, unsigned URL of the public bucket."""
    parts = urlsplit(url)
    return not parts.query and f"/{object_storage.bucket_name(Bucket.PUBLIC)}/" in parts.path


async def fetch(url: str) -> httpx.Response:
    """GET ``url`` like a client outside the platform would (no proxy)."""
    async with httpx.AsyncClient(trust_env=False, timeout=30) as http:
        return await http.get(url)


async def assert_metadata_free_webp(url: str, *, longest_side: int) -> None:
    """The derivative behind ``url`` is a WebP without EXIF/XMP, at most ``longest_side`` px,
    served with the Cache-Control of its bucket (shared caches never keep private ones)."""
    response = await fetch(url)
    assert response.status_code == 200, response.status_code
    assert response.headers["content-type"] == DERIVATIVE_CONTENT_TYPE
    expected_cache = PUBLIC_CACHE_CONTROL if is_public_url(url) else PRIVATE_CACHE_CONTROL
    assert response.headers.get("cache-control") == expected_cache
    with Image.open(io.BytesIO(response.content)) as image:
        image.load()
        assert image.format == "WEBP"
        assert not image.getexif()
        assert "exif" not in image.info
        assert "xmp" not in image.info
        assert max(image.size) <= longest_side


def has_gps_exif(data: bytes) -> bool:
    """Whether encoded photo bytes carry an EXIF GPS block."""
    with Image.open(io.BytesIO(data)) as image:
        return bool(image.getexif().get_ifd(0x8825))


# --- Everything together ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Platform:
    """What a scenario drives (API, workers) and inspects (committed state)."""

    client: httpx.AsyncClient
    session: AsyncSession
    background: Background
    deps: VerificationDeps
    settings: Settings
    anemone: SpeciesBrief
    upload_to_presigned: UploadToPresigned

    async def register(self, prefix: str, display_name: str | None = None) -> MobileUser:
        return await register_user(self.client, prefix=prefix, display_name=display_name)

    async def submit_photo(self, user: MobileUser, photo: bytes, point: RawPoint) -> uuid.UUID:
        """Upload ``photo`` and submit it as an Anemone coronaria: 202 ``pending``."""
        media_id = await user.upload_photo(self.upload_to_presigned, photo)
        response = await user.submit(anemone_body(media_id, self.anemone, point))
        assert response.status_code == 202, response.text
        body = response.json()
        assert body["status"] == "pending"
        point.assert_not_in(body)
        return uuid.UUID(body["id"])

    async def view(self, viewer: MobileUser | None, observation_id: uuid.UUID) -> httpx.Response:
        """``GET /observations/{id}`` as ``viewer`` (``None``: anonymously)."""
        if viewer is None:
            return await anonymous_get(self.client, f"/observations/{observation_id}")
        return await viewer.observation(observation_id)

    async def relay_and_verify(self, deps: VerificationDeps | None = None) -> HandlingResult:
        """Relay the one pending submission and run the consumer on its delivery."""
        (delivery,) = await self.background.relay_verify_tasks(1)
        return await self.background.verify(delivery, deps or self.deps)
