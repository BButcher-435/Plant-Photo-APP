"""Cached map points and recent cards never outlive a deletion, revocation or
visibility change, and map photos are public-bucket URLs only (never presigned).

The point tiles and recent cards are cached for ``map.points_cache_seconds``.
Deleting an observation (or revoking a duplicate) moves its photo back to the
private bucket; a map request inside the TTL must neither list the
observation nor hand out a (presigned) URL of the now-private photo.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings, Settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.storage import Bucket, object_storage
from app.modules.map.consumers import MapDeps
from app.modules.map.service import POINTS_CACHE_NAMESPACE, RECENT_CACHE_NAMESPACE
from app.modules.media.models import MediaAsset
from app.modules.media.service import DISPLAY_VARIANT, THUMBNAIL_VARIANT
from app.modules.observations.enums import ObservationStatus, RejectionReason
from app.modules.observations.models import Observation
from tests.factories.auth import create_user
from tests.factories.media import insert_media_asset
from tests.factories.species import create_species
from tests.integration.map.helpers import (
    MAP_API,
    SPIL_BBOX,
    map_cache_keys,
    near_cell,
    verified_observation,
)

PRESIGNED_MARKER = "X-Amz-Signature"


def _variants(bucket: Bucket, key_id: uuid.UUID) -> dict[str, dict[str, str]]:
    return {
        THUMBNAIL_VARIANT: {"bucket": bucket.value, "key": f"derived/{key_id}/thumb.webp"},
        DISPLAY_VARIANT: {"bucket": bucket.value, "key": f"derived/{key_id}/display.webp"},
    }


async def _published_observation(
    session: AsyncSession, deps: MapDeps, security: SecuritySettings, **values: Any
) -> Observation:
    """A verified public observation (exact public point) whose photo is published."""
    owner = await create_user(session, settings=security)
    species = await create_species(session, common_name_tr="Çam")
    media_id = await insert_media_asset(
        session, owner_id=owner.id, variants=_variants(Bucket.PUBLIC, uuid.uuid4())
    )
    return await verified_observation(
        session,
        deps,
        user_id=owner.id,
        species_id=species.id,
        media_id=media_id,
        requested=LocationVisibility.EXACT,
        **values,
    )


async def _make_photo_private(session: AsyncSession, media_id: uuid.UUID) -> None:
    """What ``sync_media_visibility`` does after a deletion or revocation."""
    variants = await session.scalar(sa.select(MediaAsset.variants).where(MediaAsset.id == media_id))
    assert isinstance(variants, Mapping)
    moved = {name: {**value, "bucket": Bucket.ORIGINALS.value} for name, value in variants.items()}
    await session.execute(
        sa.update(MediaAsset).where(MediaAsset.id == media_id).values(variants=moved)
    )
    await session.commit()


async def _delete(session: AsyncSession, observation: Observation) -> None:
    """``DELETE /observations/{id}``: soft delete, then the photo goes private."""
    await session.execute(
        sa.update(Observation)
        .where(Observation.id == observation.id)
        .values(deleted_at=datetime.now(UTC))
    )
    await session.commit()
    await _make_photo_private(session, observation.media_id)


async def _revoke(session: AsyncSession, observation: Observation) -> None:
    """A duplicate revocation: rejected as a duplicate, photo private."""
    await session.execute(
        sa.update(Observation)
        .where(Observation.id == observation.id)
        .values(status=ObservationStatus.REJECTED, rejection_reason=RejectionReason.DUPLICATE)
    )
    await session.commit()
    await _make_photo_private(session, observation.media_id)


async def _make_followers_only(session: AsyncSession, observation: Observation) -> None:
    await session.execute(
        sa.update(Observation)
        .where(Observation.id == observation.id)
        .values(visibility=ContentVisibility.FOLLOWERS)
    )
    await session.commit()


async def _points(client: httpx.AsyncClient, zoom: int = 15) -> httpx.Response:
    response = await client.get(f"{MAP_API}/observations", params={"bbox": SPIL_BBOX, "zoom": zoom})
    assert response.status_code == 200, response.text
    return response


async def _recent(client: httpx.AsyncClient) -> httpx.Response:
    response = await client.get(f"{MAP_API}/recent", params={"near": near_cell()})
    assert response.status_code == 200, response.text
    return response


def _public_url(media: Mapping[str, Any], name: str) -> None:
    url = media[name]
    public_bucket = object_storage.bucket_name(Bucket.PUBLIC)
    assert isinstance(url, str)
    assert public_bucket in url
    assert PRESIGNED_MARKER not in url


Change = Callable[[AsyncSession, Observation], Awaitable[None]]


@pytest.mark.parametrize("change", [_delete, _revoke, _make_followers_only])
async def test_a_cached_point_disappears_once_its_observation_is_no_longer_public(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
    api_settings: Settings,
    change: Change,
) -> None:
    observation = await _published_observation(session, map_deps, fast_security)
    warm = await _points(client)
    (point,) = warm.json()["points"]
    assert point["observation_id"] == str(observation.id)
    _public_url(point["media"], "thumb_url")
    _public_url(point["media"], "display_url")
    cached_keys = await map_cache_keys(api_settings, POINTS_CACHE_NAMESPACE)
    assert cached_keys

    await change(session, observation)
    response = await _points(client)

    # The tile is still cached, but the observation is checked again.
    assert await map_cache_keys(api_settings, POINTS_CACHE_NAMESPACE) == cached_keys
    assert response.json() == {"mode": "points", "points": []}
    assert str(observation.id) not in response.text
    assert PRESIGNED_MARKER not in response.text


@pytest.mark.parametrize("change", [_delete, _revoke, _make_followers_only])
async def test_a_cached_recent_card_disappears_once_its_observation_is_no_longer_public(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
    api_settings: Settings,
    change: Change,
) -> None:
    observation = await _published_observation(session, map_deps, fast_security)
    warm = await _recent(client)
    (card,) = warm.json()["items"]
    assert card["observation_id"] == str(observation.id)
    assert card["user"] is not None
    _public_url(card["media"], "thumb_url")
    _public_url(card["media"], "display_url")
    assert await map_cache_keys(api_settings, RECENT_CACHE_NAMESPACE)

    await change(session, observation)
    response = await _recent(client)

    assert await map_cache_keys(api_settings, RECENT_CACHE_NAMESPACE)
    assert response.json() == {"items": []}
    assert str(observation.id) not in response.text
    assert PRESIGNED_MARKER not in response.text


async def test_cached_clusters_count_only_observations_that_are_still_public(
    app: FastAPI,
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    app.state.settings = app.state.settings.model_copy(
        update={"map": app.state.settings.map.model_copy(update={"points_max": 1})}
    )
    await _published_observation(session, map_deps, fast_security)
    removed = await _published_observation(session, map_deps, fast_security)
    warm = await _points(client, zoom=12)
    assert warm.json()["mode"] == "clusters"
    assert sum(cluster["count"] for cluster in warm.json()["clusters"]) == 2

    await _delete(session, removed)
    response = await _points(client, zoom=12)

    assert response.json()["mode"] == "clusters"
    assert sum(cluster["count"] for cluster in response.json()["clusters"]) == 1


async def test_a_photo_not_in_the_public_bucket_is_never_presigned_on_the_map(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    # Verified and public, but the photo's publication has not happened yet
    # (or failed and waits for the reconcile task): its derivatives are private.
    owner = await create_user(session, settings=fast_security)
    species = await create_species(session)
    media_id = await insert_media_asset(
        session, owner_id=owner.id, variants=_variants(Bucket.ORIGINALS, uuid.uuid4())
    )
    observation = await verified_observation(
        session,
        map_deps,
        user_id=owner.id,
        species_id=species.id,
        media_id=media_id,
        requested=LocationVisibility.EXACT,
    )

    points = await _points(client)
    recent = await _recent(client)

    (point,) = points.json()["points"]
    (card,) = recent.json()["items"]
    assert point["observation_id"] == card["observation_id"] == str(observation.id)
    assert point["media"] == {"thumb_url": None, "display_url": None}
    assert card["media"] == {"thumb_url": None, "display_url": None}
    assert PRESIGNED_MARKER not in points.text
    assert PRESIGNED_MARKER not in recent.text
