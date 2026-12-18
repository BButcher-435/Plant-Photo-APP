"""Photo URLs never carry the uploader's id (derivative keys are
``derived/<purpose>/<yyyy>/<mm>/<media_id>/<variant>.<ext>``): observation
detail, map points, recent map cards and feed items."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import h3
import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.redis import redis_manager
from app.modules.feed import consumers as feed_consumers
from app.modules.feed.timeline import TimelineStore
from app.modules.map import consumers as map_consumers
from app.modules.observations.enums import ObservationStatus
from tests.factories.auth import create_user
from tests.factories.events import envelope, verified_event
from tests.factories.media import create_processed_media
from tests.factories.observations import SPIL_LATITUDE, SPIL_LONGITUDE, create_observation
from tests.factories.species import create_species

API = "/api/v1"


def _urls(document: Any) -> Iterator[str]:
    """Every ``*_url`` string value in a JSON document."""
    if isinstance(document, dict):
        for key, value in document.items():
            if key.endswith("_url") and isinstance(value, str):
                yield value
            else:
                yield from _urls(value)
    elif isinstance(document, list):
        for item in document:
            yield from _urls(item)


def _assert_owner_free(document: Any, *, owner_id: uuid.UUID, media_id: uuid.UUID) -> None:
    urls = list(_urls(document))
    assert urls, "the photo URLs are missing"
    for url in urls:
        assert str(media_id) in url
        assert str(owner_id) not in url
        assert owner_id.hex not in url


@pytest.mark.usefixtures("worker_resources")
async def test_published_photo_urls_never_name_the_uploader(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    owner = await create_user(session)
    species = await create_species(session, category_code="tree")
    processed = await create_processed_media(
        session,
        owner_id=owner.id,
        seed=97,
        visibility=ContentVisibility.PUBLIC,
        settings=api_settings,
    )
    observation = await create_observation(
        session,
        user_id=owner.id,
        media_id=processed.media_id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        requested=LocationVisibility.EXACT,
        is_location_sensitive=False,
    )
    delivery = envelope(verified_event(observation))
    map_deps = map_consumers.MapDeps(session_factory=db.sessionmaker, settings=api_settings)
    store = TimelineStore(
        redis_manager.client, key_prefix=redis_manager.key_prefix, settings=api_settings.feed
    )
    feed_deps = feed_consumers.FeedDeps(
        session_factory=db.sessionmaker, settings=api_settings, store=store
    )
    assert await map_consumers.handle(delivery, deps=map_deps) is map_consumers.MapOutcome.COUNTED
    assert (
        await feed_consumers.handle(delivery, deps=feed_deps)
        is feed_consumers.FeedOutcome.PUBLISHED
    )
    for location in processed.variants.values():
        assert str(owner.id) not in location.key

    detail = await client.get(f"{API}/observations/{observation.id}")
    points = await client.get(
        f"{API}/map/observations", params={"bbox": "27.40,38.58,27.50,38.64", "zoom": 14}
    )
    recent = await client.get(
        f"{API}/map/recent",
        params={"near": h3.latlng_to_cell(SPIL_LATITUDE, SPIL_LONGITUDE, 7)},
    )
    explore = await client.get(f"{API}/feed/explore")

    for response in (detail, points, recent, explore):
        assert response.status_code == 200, response.text
    assert detail.json()["media"]["display_url"] is not None
    (point,) = points.json()["points"]
    (card,) = recent.json()["items"]
    (item,) = explore.json()["items"]
    for document in (detail.json(), point, card, item):
        _assert_owner_free(document, owner_id=owner.id, media_id=processed.media_id)
