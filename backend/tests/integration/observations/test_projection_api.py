"""The observations projection API (Phase 3): facts, locks, map points, cards.

Every function returns the public representation of a location only; the
raw point is never read (statement capture) and a hidden location yields no
point and no cell.
"""

from __future__ import annotations

import asyncio
import math
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import h3
import pytest
import sqlalchemy as sa
from shapely import wkb
from shapely.geometry import Point, box
from sqlalchemy import event
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility, LocationVisibility
from app.core.geo import BBox, PublicPoint
from app.modules.observations import service
from app.modules.observations.enums import ObservationStatus, VerificationMethod
from app.modules.observations.geo import InvalidCoordinatesError
from app.modules.observations.models import Observation
from app.modules.species.service import SpeciesBrief
from tests.factories.auth import create_user
from tests.factories.feed import bulk_observation_posts
from tests.factories.observations import (
    DEFAULT_OBSERVED_AT,
    ISTANBUL_LATITUDE,
    ISTANBUL_LONGITUDE,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
    create_observation,
)
from tests.factories.species import create_species
from tests.locks import backend_pid, wait_until_blocked
from tests.privacy import check_test_point

# Near Spil (about 2.3 km away) and far from it (about 38 km north).
NEAR_LATITUDE, NEAR_LONGITUDE = 38.6301, 27.4612
FAR_LATITUDE, FAR_LONGITUDE = 38.9501, 27.4512
# A viewport around Manisa that contains Spil and NEAR but not FAR or Istanbul.
MANISA_BBOX = BBox(min_lon=27.2, min_lat=38.4, max_lon=27.8, max_lat=38.8)


@contextmanager
def captured_sql(session: AsyncSession) -> Iterator[list[str]]:
    """Every SQL statement the session's engine sends while the block runs."""
    statements: list[str] = []
    engine = session.bind.sync_engine  # type: ignore[union-attr]

    def record(*args: Any) -> None:
        statements.append(str(args[2]))

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


async def _observer(session: AsyncSession) -> uuid.UUID:
    return (await create_user(session)).id


async def _species(session: AsyncSession, category: str = "tree", **values: Any) -> SpeciesBrief:
    return await create_species(session, category_code=category, **values)


async def _verified(
    session: AsyncSession,
    user_id: uuid.UUID,
    species: SpeciesBrief,
    *,
    latitude: float = SPIL_LATITUDE,
    longitude: float = SPIL_LONGITUDE,
    requested: LocationVisibility = LocationVisibility.EXACT,
    sensitive: bool = False,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    **values: Any,
) -> Observation:
    return await create_observation(
        session,
        user_id=user_id,
        status=values.pop("status", ObservationStatus.VERIFIED),
        species_id=species.id,
        latitude=latitude,
        longitude=longitude,
        requested=requested,
        is_location_sensitive=sensitive,
        visibility=visibility,
        **values,
    )


async def _set_verified_at(
    session: AsyncSession, observation_id: uuid.UUID, when: datetime
) -> None:
    await session.execute(
        sa.update(Observation)
        .where(Observation.id == observation_id)
        .values(verified_at=when)
        .execution_options(synchronize_session=False)
    )
    await session.commit()


# --- Projection facts -----------------------------------------------------------


async def test_facts_carry_the_public_representation_and_the_species_category(
    session: AsyncSession,
) -> None:
    user_id = await _observer(session)
    species = await _species(session, "tree")
    # The upload's category ("flower") is not the verified species' category.
    observation = await _verified(session, user_id, species, category_code="flower")

    facts = await service.get_projection_facts(session, [observation.id, uuid.uuid4()])

    assert set(facts) == {observation.id}
    fact = facts[observation.id]
    assert fact.observation_id == observation.id
    assert fact.user_id == user_id
    assert fact.status is ObservationStatus.VERIFIED
    assert fact.is_deleted is False
    assert fact.visibility is ContentVisibility.PUBLIC
    assert fact.location_visibility is LocationVisibility.EXACT
    assert fact.species_id == species.id
    assert fact.category_code == "tree"
    assert fact.is_location_sensitive is False
    assert fact.observed_at == DEFAULT_OBSERVED_AT
    assert fact.verified_at is not None
    assert fact.verification_method is VerificationMethod.AUTOMATIC
    assert fact.confidence_score == pytest.approx(0.91)
    assert fact.media_id == observation.media_id
    # Exact location: the public point is the stored public point.
    assert fact.public_point == PublicPoint(SPIL_LATITUDE, SPIL_LONGITUDE)
    assert fact.cell == observation.generalized_grid_id
    assert fact.cell_resolution == 7


async def test_a_sensitive_location_is_the_generalized_cell_centre(session: AsyncSession) -> None:
    check_test_point(SPIL_LATITUDE, SPIL_LONGITUDE)
    user_id = await _observer(session)
    species = await _species(session, is_endemic=True)
    observation = await _verified(session, user_id, species, sensitive=True)

    facts = await service.lock_projection_facts(session, observation.id)
    await session.commit()

    assert facts is not None
    centre = h3.cell_to_latlng(h3.latlng_to_cell(SPIL_LATITUDE, SPIL_LONGITUDE, 6))
    assert facts.public_point is not None
    assert facts.public_point.latitude == pytest.approx(centre[0], abs=1e-9)
    assert facts.public_point.longitude == pytest.approx(centre[1], abs=1e-9)
    assert abs(facts.public_point.latitude - SPIL_LATITUDE) >= 0.005
    assert facts.location_visibility is LocationVisibility.GENERALIZED
    assert facts.cell_resolution == 6
    assert facts.is_location_sensitive is True


async def test_a_hidden_location_has_no_point_and_no_cell(session: AsyncSession) -> None:
    user_id = await _observer(session)
    species = await _species(session)
    observation = await _verified(session, user_id, species, requested=LocationVisibility.HIDDEN)

    locked = await service.lock_projection_facts(session, observation.id)
    await session.commit()
    (between,) = await service.verified_observations_between(
        session, user_id, DEFAULT_OBSERVED_AT, DEFAULT_OBSERVED_AT + timedelta(seconds=1)
    )
    listed = (await service.get_projection_facts(session, [observation.id]))[observation.id]

    for facts in (locked, between, listed):
        assert facts is not None
        assert facts.location_visibility is LocationVisibility.HIDDEN
        assert facts.public_point is None
        assert facts.cell is None
        assert facts.cell_resolution is None


async def test_facts_of_unverified_deleted_and_unknown_observations(session: AsyncSession) -> None:
    user_id = await _observer(session)
    pending = await create_observation(session, user_id=user_id, category_code="flower")
    species = await _species(session)
    deleted = await _verified(session, user_id, species, deleted=True)

    facts = await service.get_projection_facts(session, [pending.id, deleted.id])

    assert facts[pending.id].species_id is None
    # Without a verified species there is no category (the upload's is ignored).
    assert facts[pending.id].category_code is None
    assert facts[pending.id].status is ObservationStatus.PENDING
    assert facts[pending.id].verification_method is None
    assert facts[deleted.id].is_deleted is True
    assert await service.lock_projection_facts(session, uuid.uuid4()) is None
    assert await service.get_projection_facts(session, []) == {}


# --- FOR SHARE against a concurrent deletion ------------------------------------


async def test_the_share_lock_blocks_a_deletion_until_the_consumer_commits(
    session: AsyncSession,
) -> None:
    user_id = await _observer(session)
    species = await _species(session)
    observation = await _verified(session, user_id, species)
    engine = session.bind

    async with AsyncSession(engine) as consumer, AsyncSession(engine) as deleter:
        await consumer.begin()
        facts = await service.lock_projection_facts(consumer, observation.id)
        assert facts is not None
        assert facts.is_deleted is False

        await deleter.begin()
        await deleter.execute(sa.text("SET LOCAL lock_timeout = '300ms'"))
        with pytest.raises(DBAPIError, match="lock timeout"):
            await service.lock_own_observation(deleter, observation.id, user_id=user_id)
        await deleter.rollback()

        await consumer.commit()
        async with deleter.begin():
            locked = await service.lock_own_observation(deleter, observation.id, user_id=user_id)
            assert service.soft_delete(deleter, locked, now=datetime.now(UTC)) is True


async def test_a_consumer_waits_for_a_pending_deletion_and_then_sees_it(
    session: AsyncSession,
) -> None:
    user_id = await _observer(session)
    species = await _species(session)
    observation = await _verified(session, user_id, species)
    engine = session.bind

    async with AsyncSession(engine) as consumer, AsyncSession(engine) as deleter:
        await deleter.begin()
        locked = await service.lock_own_observation(deleter, observation.id, user_id=user_id)
        service.soft_delete(deleter, locked, now=datetime.now(UTC))
        await deleter.flush()

        async def read_facts() -> service.ProjectionFacts | None:
            async with consumer.begin():
                return await service.lock_projection_facts(consumer, observation.id)

        waiting = asyncio.create_task(read_facts())
        await wait_until_blocked(session, waiting, holder_pid=await backend_pid(deleter))

        await deleter.commit()
        facts = await asyncio.wait_for(waiting, timeout=10)

    assert facts is not None
    assert facts.is_deleted is True


# --- Per-user verified observations ---------------------------------------------


async def test_verified_species_of_a_user_count_live_verified_observations(
    session: AsyncSession,
) -> None:
    user_id = await _observer(session)
    other_id = await _observer(session)
    first, second = await _species(session), await _species(session)
    await _verified(session, user_id, first)
    await _verified(session, user_id, first)
    await _verified(session, user_id, second)
    await _verified(session, user_id, second, deleted=True)
    await _verified(session, user_id, second, status=ObservationStatus.REJECTED)
    await create_observation(session, user_id=user_id, status=ObservationStatus.EXPERT_REVIEW)
    await _verified(session, other_id, first)

    counts = await service.verified_species_of_user(session, user_id)

    assert counts == sorted([(first.id, 2), (second.id, 1)])
    assert await service.verified_species_of_user(session, uuid.uuid4()) == []


async def test_verified_species_of_a_user_of_one_content_visibility(
    session: AsyncSession,
) -> None:
    user_id = await _observer(session)
    first, second = await _species(session), await _species(session)
    await _verified(session, user_id, first)
    await _verified(session, user_id, first, visibility=ContentVisibility.PRIVATE)
    await _verified(session, user_id, second, visibility=ContentVisibility.FOLLOWERS)

    public = await service.verified_species_of_user(
        session, user_id, visibility=ContentVisibility.PUBLIC
    )
    followers = await service.verified_species_of_user(
        session, user_id, visibility=ContentVisibility.FOLLOWERS
    )

    assert public == [(first.id, 1)]
    assert followers == [(second.id, 1)]
    assert await service.verified_species_of_user(session, user_id) == sorted(
        [(first.id, 2), (second.id, 1)]
    )


async def test_verified_observations_between_a_half_open_interval_oldest_first(
    session: AsyncSession,
) -> None:
    user_id = await _observer(session)
    species = await _species(session)
    start = datetime(2026, 5, 1, tzinfo=UTC)
    end = datetime(2026, 5, 31, tzinfo=UTC)
    at_start = await _verified(session, user_id, species, observed_at=start)
    middle = await _verified(session, user_id, species, observed_at=start + timedelta(days=3))
    later = await _verified(session, user_id, species, observed_at=start + timedelta(days=9))
    await _verified(session, user_id, species, observed_at=end)
    await _verified(session, user_id, species, observed_at=start - timedelta(seconds=1))
    await _verified(session, user_id, species, observed_at=middle.observed_at, deleted=True)
    await create_observation(session, user_id=user_id, observed_at=middle.observed_at)

    facts = await service.verified_observations_between(session, user_id, start, end)
    limited = await service.verified_observations_between(session, user_id, start, end, limit=2)

    assert [fact.observation_id for fact in facts] == [at_start.id, middle.id, later.id]
    assert [fact.observation_id for fact in limited] == [at_start.id, middle.id]
    assert await service.verified_observations_between(session, user_id, start, end, limit=0) == []


# --- Contest regions --------------------------------------------------------------


def _region_around(latitude: float, longitude: float, half_side: float) -> Any:
    return box(
        longitude - half_side, latitude - half_side, longitude + half_side, latitude + half_side
    )


async def test_region_membership_uses_the_public_location_never_the_raw_point(
    session: AsyncSession,
) -> None:
    check_test_point(SPIL_LATITUDE, SPIL_LONGITUDE)
    user_id = await _observer(session)
    species = await _species(session, is_endemic=True)
    generalized = await _verified(session, user_id, species, sensitive=True)
    facts = await service.lock_projection_facts(session, generalized.id)
    await session.commit()
    assert facts is not None
    assert facts.public_point is not None
    centre = facts.public_point
    # Around the cell centre but excluding the raw point, and the opposite.
    around_centre = _region_around(centre.latitude, centre.longitude, 0.002)
    around_raw = _region_around(SPIL_LATITUDE, SPIL_LONGITUDE, 0.002)
    assert not around_centre.contains(Point(SPIL_LONGITUDE, SPIL_LATITUDE))

    with captured_sql(session) as statements:
        covers_centre = await service.observation_in_region(
            session, generalized.id, wkb.dumps(around_centre)
        )
        covers_raw = await service.observation_in_region(
            session, generalized.id, wkb.dumps(around_raw, srid=4326)
        )

    assert covers_centre is True
    assert covers_raw is False
    assert statements
    assert not [statement for statement in statements if "raw_location" in statement]


async def test_hidden_and_unknown_observations_are_never_in_a_region(
    session: AsyncSession,
) -> None:
    user_id = await _observer(session)
    species = await _species(session)
    hidden = await _verified(session, user_id, species, requested=LocationVisibility.HIDDEN)
    everywhere = wkb.dumps(box(-180, -90, 180, 90))

    assert await service.observation_in_region(session, hidden.id, everywhere) is False
    assert await service.observation_in_region(session, uuid.uuid4(), everywhere) is False


# --- Map points ---------------------------------------------------------------------


async def test_points_in_a_bbox_exclude_everything_not_public_and_non_sensitive(
    session: AsyncSession,
) -> None:
    user_id = await _observer(session)
    tree, flower = await _species(session, "tree"), await _species(session, "flower")
    endemic = await _species(session, "flower", is_endemic=True)
    visible = await _verified(session, user_id, tree)
    near = await _verified(
        session, user_id, flower, latitude=NEAR_LATITUDE, longitude=NEAR_LONGITUDE
    )
    excluded = [
        await _verified(session, user_id, endemic, sensitive=True),
        await _verified(session, user_id, tree, requested=LocationVisibility.HIDDEN),
        await _verified(session, user_id, tree, visibility=ContentVisibility.FOLLOWERS),
        await _verified(session, user_id, tree, visibility=ContentVisibility.PRIVATE),
        await _verified(session, user_id, tree, deleted=True),
        await _verified(session, user_id, tree, status=ObservationStatus.REJECTED),
        await _verified(session, user_id, tree, latitude=FAR_LATITUDE, longitude=FAR_LONGITUDE),
        await _verified(
            session, user_id, tree, latitude=ISTANBUL_LATITUDE, longitude=ISTANBUL_LONGITUDE
        ),
    ]
    await create_observation(session, user_id=user_id, is_location_sensitive=False)
    await _set_verified_at(session, visible.id, datetime.now(UTC) - timedelta(hours=2))

    points = await service.public_points_in_bbox(
        session, bbox=MANISA_BBOX, category_code=None, species_id=None, limit=50
    )

    # Newest verification first.
    assert [point.observation_id for point in points] == [near.id, visible.id]
    assert not {point.observation_id for point in points} & {o.id for o in excluded}
    first = points[1]
    assert first.species_id == tree.id
    assert first.category_code == "tree"
    assert (first.latitude, first.longitude) == (SPIL_LATITUDE, SPIL_LONGITUDE)
    assert first.observed_at == DEFAULT_OBSERVED_AT
    assert first.media_id == visible.media_id


async def test_points_filter_by_species_category_and_limit(session: AsyncSession) -> None:
    user_id = await _observer(session)
    tree, flower = await _species(session, "tree"), await _species(session, "flower")
    tree_point = await _verified(session, user_id, tree, category_code="flower")
    flower_point = await _verified(
        session, user_id, flower, latitude=NEAR_LATITUDE, longitude=NEAR_LONGITUDE
    )

    async def ids(**filters: Any) -> list[uuid.UUID]:
        values: dict[str, Any] = {"category_code": None, "species_id": None, "limit": 50}
        values.update(filters)
        points = await service.public_points_in_bbox(session, bbox=MANISA_BBOX, **values)
        return [point.observation_id for point in points]

    # The category is the verified species' one, not the upload's ("flower").
    assert await ids(category_code="tree") == [tree_point.id]
    assert await ids(category_code="flower") == [flower_point.id]
    assert await ids(category_code="mountain") == []
    assert await ids(category_code="no_such_category") == []
    assert await ids(species_id=flower.id) == [flower_point.id]
    assert await ids(species_id=flower.id, category_code="tree") == []
    assert len(await ids(limit=1)) == 1
    assert await ids(limit=0) == []


async def test_recent_points_near_a_place_within_the_radius_and_window(
    session: AsyncSession,
) -> None:
    user_id = await _observer(session)
    species = await _species(session)
    endemic = await _species(session, is_endemic=True)
    now = datetime.now(UTC)
    spil = await _verified(session, user_id, species)
    near = await _verified(
        session, user_id, species, latitude=NEAR_LATITUDE, longitude=NEAR_LONGITUDE
    )
    old = await _verified(
        session, user_id, species, latitude=NEAR_LATITUDE, longitude=NEAR_LONGITUDE
    )
    far = await _verified(session, user_id, species, latitude=FAR_LATITUDE, longitude=FAR_LONGITUDE)
    sensitive = await _verified(session, user_id, endemic, sensitive=True)
    hidden = await _verified(session, user_id, species, requested=LocationVisibility.HIDDEN)
    followers = await _verified(session, user_id, species, visibility=ContentVisibility.FOLLOWERS)
    await _set_verified_at(session, spil.id, now - timedelta(days=2))
    await _set_verified_at(session, near.id, now - timedelta(days=1))
    await _set_verified_at(session, old.id, now - timedelta(days=40))

    points = await service.recent_public_near(
        session,
        latitude=SPIL_LATITUDE,
        longitude=SPIL_LONGITUDE,
        radius_km=25.0,
        since=now - timedelta(days=30),
        limit=10,
    )
    small_radius = await service.recent_public_near(
        session,
        latitude=SPIL_LATITUDE,
        longitude=SPIL_LONGITUDE,
        radius_km=1.0,
        since=now - timedelta(days=30),
        limit=10,
    )
    wide = await service.recent_public_near(
        session,
        latitude=SPIL_LATITUDE,
        longitude=SPIL_LONGITUDE,
        radius_km=60.0,
        since=now - timedelta(days=30),
        limit=1,
    )

    returned = [point.observation_id for point in points]
    assert returned == [near.id, spil.id]
    assert not set(returned) & {old.id, far.id, sensitive.id, hidden.id, followers.id}
    assert [point.observation_id for point in small_radius] == [spil.id]
    # Newest first: ``far`` (verified just now) leads a 60 km search.
    assert [point.observation_id for point in wide] == [far.id]
    assert points[0].category_code == species.category_code


async def test_recent_near_prefilters_with_the_public_location_gist_index(
    session: AsyncSession,
) -> None:
    query = service.recent_public_near_query(
        latitude=SPIL_LATITUDE,
        longitude=SPIL_LONGITUDE,
        radius_km=25.0,
        since=datetime.now(UTC) - timedelta(days=30),
        limit=20,
    )
    compiled = query.compile(dialect=session.bind.dialect)  # type: ignore[union-attr]
    parameters = tuple(compiled.params[name] for name in compiled.positiontup or ())

    # The plan depends on statistics: on a near-empty table, or with the statistics
    # other tests left behind, the btrees matching ``status = 'verified'`` cost as
    # little as the spatial prefilter. The test therefore builds its own: verified
    # public observations elsewhere (Istanbul, ~300 km away), analysed, all in one
    # transaction that is rolled back. ANALYZE samples the transaction's own rows and
    # its column statistics roll back with it (the row and page counts it writes in
    # place are reset by the truncation after the test), so nothing is left for others.
    try:
        author = await create_user(session, commit=False)
        elsewhere = await create_species(session, commit=False)
        await bulk_observation_posts(
            session,
            author_ids=[author.id],
            species_ids=[elsewhere.id],
            posts_per_author=400,
            center=(ISTANBUL_LATITUDE, ISTANBUL_LONGITUDE),
            commit=False,
        )
        await session.execute(sa.text("ANALYZE observations"))
        await session.execute(sa.text("SET LOCAL enable_seqscan = off"))
        connection = await session.connection()
        result = await connection.exec_driver_sql(f"EXPLAIN {compiled.string}", parameters)
        plan = "\n".join(str(row[0]) for row in result)
    finally:
        await session.rollback()

    assert "ix_observations_public_location" in plan
    assert "&&" in plan


@pytest.mark.parametrize(
    ("latitude", "radius_km", "expected"),
    [
        (0.0, 111.32, 1.0),
        (60.0, 55.66, 1.0),
        (38.61, 25.0, 25.0 / (111.32 * math.cos(math.radians(38.61)))),
        (0.0, 0.001, 0.0001),
        (0.0, 5000.0, 10.0),
        (90.0, 1.0, 10.0),
    ],
)
def test_the_prefilter_box_covers_the_radius(
    latitude: float, radius_km: float, expected: float
) -> None:
    assert service.expand_degrees(latitude, radius_km) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("latitude", "longitude", "radius_km", "error"),
    [
        (91.0, 27.0, 10.0, InvalidCoordinatesError),
        (38.0, math.nan, 10.0, InvalidCoordinatesError),
        (38.0, 27.0, 0.0, ValueError),
        (38.0, 27.0, math.inf, ValueError),
    ],
)
async def test_recent_near_rejects_invalid_input(
    session: AsyncSession,
    latitude: float,
    longitude: float,
    radius_km: float,
    error: type[Exception],
) -> None:
    with pytest.raises(error):
        await service.recent_public_near(
            session,
            latitude=latitude,
            longitude=longitude,
            radius_km=radius_km,
            since=datetime.now(UTC),
            limit=5,
        )


# --- Cards and public ids ---------------------------------------------------------


async def test_cards_render_the_public_location_of_any_observation(session: AsyncSession) -> None:
    user_id = await _observer(session)
    species = await _species(session, "insect")
    exact = await _verified(session, user_id, species, altitude_m=74.0)
    hidden = await _verified(session, user_id, species, requested=LocationVisibility.HIDDEN)
    pending = await create_observation(session, user_id=user_id, deleted=True)

    cards = await service.observation_cards(
        session, [exact.id, hidden.id, pending.id, uuid.uuid4()]
    )

    assert set(cards) == {exact.id, hidden.id, pending.id}
    card = cards[exact.id]
    assert card.user_id == user_id
    assert card.species_id == species.id
    assert card.category_code == "insect"
    assert card.status is ObservationStatus.VERIFIED
    assert card.visibility is ContentVisibility.PUBLIC
    assert card.is_deleted is False
    assert card.media_id == exact.media_id
    assert card.verified_at is not None
    assert card.location == service.public_location(exact)
    assert card.location.latitude == SPIL_LATITUDE
    assert card.location.public_altitude_m == 74.0
    assert cards[hidden.id].location == service.PublicLocation(
        LocationVisibility.HIDDEN, None, None, None, None, None
    )
    assert cards[pending.id].is_deleted is True
    assert cards[pending.id].category_code is None
    assert await service.observation_cards(session, []) == {}


async def test_public_ids_and_media_are_verified_live_and_content_public(
    session: AsyncSession,
) -> None:
    user_id = await _observer(session)
    species = await _species(session)
    public = await _verified(session, user_id, species)
    # Location privacy does not matter here: content visibility does.
    sensitive = await _verified(session, user_id, species, sensitive=True)
    others = [
        await _verified(session, user_id, species, visibility=ContentVisibility.FOLLOWERS),
        await _verified(session, user_id, species, visibility=ContentVisibility.PRIVATE),
        await _verified(session, user_id, species, deleted=True),
        await create_observation(session, user_id=user_id),
    ]
    every = [public, sensitive, *others]

    ids = await service.public_observation_ids(session, [o.id for o in every])
    media = await service.public_observation_media_ids(
        session, [o.media_id for o in every] + [uuid.uuid4()]
    )

    assert ids == {public.id, sensitive.id}
    assert media == {public.media_id, sensitive.media_id}
    assert await service.public_observation_ids(session, []) == set()
    assert await service.public_observation_media_ids(session, []) == set()


async def test_no_projection_function_reads_the_raw_columns(session: AsyncSession) -> None:
    user_id = await _observer(session)
    species = await _species(session)
    observation = await _verified(session, user_id, species, altitude_m=74.0)
    ids = [observation.id]
    since = datetime.now(UTC) - timedelta(days=1)

    with captured_sql(session) as statements:
        await service.lock_projection_facts(session, observation.id)
        await session.commit()
        await service.get_projection_facts(session, ids)
        await service.verified_species_of_user(session, user_id)
        await service.verified_observations_between(
            session, user_id, since - timedelta(days=400), datetime.now(UTC)
        )
        await service.observation_in_region(session, observation.id, wkb.dumps(box(0, 0, 1, 1)))
        await service.public_points_in_bbox(
            session, bbox=MANISA_BBOX, category_code="tree", species_id=None, limit=5
        )
        await service.recent_public_near(
            session,
            latitude=SPIL_LATITUDE,
            longitude=SPIL_LONGITUDE,
            radius_km=5.0,
            since=since,
            limit=5,
        )
        await service.observation_cards(session, ids)
        await service.public_observation_ids(session, ids)
        await service.public_observation_media_ids(session, [observation.media_id])

    raw_reads = [
        statement
        for statement in statements
        if re.search(r"\braw_location\b|(?<!public_)altitude_m\b", statement)
    ]
    assert len(statements) >= 10
    assert raw_reads == []
