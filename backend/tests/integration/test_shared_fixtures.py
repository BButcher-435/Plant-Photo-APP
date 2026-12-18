"""The shared integration fixtures (``tests/integration/conftest.py``) work as documented."""

from __future__ import annotations

import uuid

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, StorageSettings
from app.core.db import db
from app.core.redis import redis_manager
from app.core.storage import Bucket, build_upload_key, object_storage
from app.model_registry import metadata
from app.modules.auth.models import User
from app.modules.badges.catalogue import DEFAULT_BADGE_CODES, DEFAULT_BADGES
from app.modules.badges.enums import BadgeTier
from app.modules.badges.models import Badge
from tests.integration.conftest import (
    TRUNCATED_TABLES,
    UploadToPresigned,
    delete_test_keys,
    truncate_application_tables,
)


def test_every_application_table_except_the_seeded_one_is_truncated() -> None:
    tables = {table.name for table in metadata.sorted_tables}

    assert set(TRUNCATED_TABLES) == tables - {"taxon_categories"}
    assert "spatial_ref_sys" not in TRUNCATED_TABLES
    assert "alembic_version" not in TRUNCATED_TABLES


def test_api_settings_use_the_session_buckets_without_relay_kicks(
    api_settings: Settings, api_storage_settings: StorageSettings, settings: Settings
) -> None:
    assert api_settings.storage == api_storage_settings
    assert api_settings.outbox.kick_on_commit is False
    assert api_settings.database == settings.database
    assert api_storage_settings.max_upload_bytes == StorageSettings().max_upload_bytes


async def test_the_client_talks_to_the_app_with_its_lifespan_running(
    app: FastAPI, client: httpx.AsyncClient, api_settings: Settings
) -> None:
    response = await client.get("/health/live")

    assert response.status_code == 200
    assert app.state.settings is api_settings
    # The lifespan initialised the process-wide resources.
    assert db.is_initialized
    assert redis_manager.is_initialized
    assert object_storage.settings == api_settings.storage


async def test_committed_rows_are_truncated_but_categories_are_kept(
    session: AsyncSession, settings: Settings
) -> None:
    session.add(User(email=f"{uuid.uuid4().hex}@example.com", password_hash="$argon2id$x"))
    await session.commit()
    categories = await session.scalar(sa.text("SELECT count(*) FROM taxon_categories"))
    assert await session.scalar(sa.text("SELECT count(*) FROM users")) == 1

    await session.rollback()
    await truncate_application_tables(settings)

    assert await session.scalar(sa.text("SELECT count(*) FROM users")) == 0
    assert await session.scalar(sa.text("SELECT count(*) FROM taxon_categories")) == categories
    assert categories


async def test_truncation_restores_the_default_badge_catalogue(
    session: AsyncSession, settings: Settings
) -> None:
    session.add(
        Badge(
            code="fixture_custom",
            name_tr="Özel",
            name_en="Custom",
            tier=BadgeTier.BRONZE,
            rule_type="unique_species_count",
        )
    )
    await session.execute(sa.delete(Badge).where(Badge.code == DEFAULT_BADGES[0].code))
    await session.commit()

    await truncate_application_tables(settings)

    codes = set(await session.scalars(sa.select(Badge.code)))
    rows = (await session.execute(sa.select(Badge.id, Badge.rule_params))).all()
    assert codes == DEFAULT_BADGE_CODES
    assert {row.id: row.rule_params for row in rows} == {
        badge.id: dict(badge.rule_params) for badge in DEFAULT_BADGES
    }


async def test_test_keys_are_deleted_from_redis(worker_resources: Settings) -> None:
    key = redis_manager.key("fixtures", uuid.uuid4().hex)
    await redis_manager.client.set(key, "1")

    await delete_test_keys(worker_resources)

    assert await redis_manager.client.exists(key) == 0


@pytest.mark.usefixtures("worker_resources")
async def test_uploads_go_through_the_presigned_form(
    upload_to_presigned: UploadToPresigned,
) -> None:
    owner = uuid.uuid4()
    key = build_upload_key(
        purpose="observation", media_id=uuid.uuid4(), content_type="image/png", owner_id=owner
    )
    upload = await object_storage.create_presigned_upload(key=key, content_type="image/png")
    data = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

    response = await upload_to_presigned(upload, data, "image/png")
    as_api_json = {"url": upload.url, "fields": upload.fields}
    replay = await upload_to_presigned(as_api_json, data, "image/png")

    assert response.is_success
    assert replay.is_success
    info = await object_storage.head_object(Bucket.ORIGINALS, key)
    assert info is not None
    assert info.size == len(data)
    promoted = await object_storage.promote_upload(key)
    assert promoted.key.startswith("ingested/")
