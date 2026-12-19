"""ORM models against the migrated schema: a realistic Manisa observation, the
location privacy guards (sensitive columns, generalisation and H3 constraints,
database errors without raw coordinates), CHECK constraints, server-generated
values, JSONB change tracking, optimistic locking, the outbox, pgvector
similarity search and the H3 heatmap."""

from __future__ import annotations

import logging
import traceback
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import h3
import pytest
import sqlalchemy as sa
import structlog
from geoalchemy2 import WKTElement
from geoalchemy2.shape import to_shape
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError, IntegrityError, InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import Settings
from app.core.db import JSONB_DICT
from app.core.enums import LocationVisibility
from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION
from app.core.logging import configure_logging
from app.core.orm import h3_cell_at_resolution_sql, iter_sensitive_columns
from app.events.enums import OutboxStatus
from app.events.models import OutboxEvent, ProcessedEvent
from app.model_registry import metadata
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User, UserProfile
from app.modules.contests.enums import ContestScoring
from app.modules.contests.models import Contest, ContestCategory
from app.modules.map.models import HeatmapCell
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import (
    EMBEDDING_DIM,
    EMBEDDING_MODEL_VERSION,
    MediaAsset,
    MediaEmbedding,
    embedding_version_clause,
)
from app.modules.messages.models import DmConversation
from app.modules.observations.enums import (
    LocationSource,
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationMethod,
    VerificationStep,
)
from app.modules.observations.models import Observation, VerificationLog
from app.modules.settings.models import UserSettings
from app.modules.social.enums import PostKind
from app.modules.social.models import Bookmark, Follow, Post
from app.modules.species.enums import IucnStatus, TaxonRank
from app.modules.species.models import Species, TaxonCategory

pytestmark = pytest.mark.integration

# Manisa city centre, where the test anemone was photographed.
OBSERVED_LAT, OBSERVED_LNG = 38.61, 27.43
# Rough extent of the Manisa plain and Mount Spil (lon/lat, WGS84).
MANISA_HABITAT_WKT = (
    "MULTIPOLYGON(((27.10 38.40, 27.80 38.40, 27.80 38.85, 27.10 38.85, 27.10 38.40)))"
)
SENSITIVE_H3_RESOLUTION = MAX_SENSITIVE_H3_RESOLUTION
USER_GENERALIZED_H3_RESOLUTION = 7
OBSERVED_AT = datetime(2026, 3, 14, 10, 30, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class ManisaScenario:
    user: User
    species: Species
    media: MediaAsset
    observation: Observation


def _point(lng: float, lat: float) -> WKTElement:
    return WKTElement(f"POINT({lng} {lat})", srid=4326)


def _user(handle: str) -> User:
    return User(
        email=f"{handle}@example.com",
        password_hash="$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHQ$aGFzaGhhc2hoYXNo",
    )


def _media(owner: User, name: str) -> MediaAsset:
    return MediaAsset(
        owner_id=owner.id,
        purpose=MediaPurpose.OBSERVATION,
        status=MediaStatus.PROCESSED,
        bucket="circuif-originals",
        object_key=f"observations/{owner.id}/{name}.jpg",
        content_type="image/jpeg",
        byte_size=2_457_600,
        width=4032,
        height=3024,
    )


def _update_observation(observation_id: uuid.UUID, **values: object) -> sa.Update:
    # No session synchronisation: a rejected UPDATE leaves the identity map untouched.
    return (
        sa.update(Observation)
        .where(Observation.id == observation_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )


@asynccontextmanager
async def violates(session: AsyncSession, constraint: str) -> AsyncIterator[None]:
    """Expect the block (flushed on exit) to violate ``constraint``.

    The work runs in a SAVEPOINT, so the failure leaves the session usable.
    """
    with pytest.raises(IntegrityError, match=f'"{constraint}"'):
        async with session.begin_nested():
            yield


@pytest.fixture
async def manisa(db_session: AsyncSession) -> ManisaScenario:
    user = _user("ayse.demir")
    db_session.add(user)
    await db_session.flush()

    cell = h3.latlng_to_cell(OBSERVED_LAT, OBSERVED_LNG, SENSITIVE_H3_RESOLUTION)
    cell_lat, cell_lng = h3.cell_to_latlng(cell)
    species = Species(
        scientific_name="Anemone coronaria",
        common_name_tr="Anemon lalesi",
        common_name_en="Poppy anemone",
        category_code="flower",
        taxon_rank=TaxonRank.SPECIES,
        kingdom="Plantae",
        family="Ranunculaceae",
        genus="Anemone",
        # Endemic to the Aegean region for the purpose of this scenario.
        is_endemic=True,
        endemic_region="Ege Bölgesi",
        iucn_status=IucnStatus.LEAST_CONCERN,
        habitat_polygon=WKTElement(MANISA_HABITAT_WKT, srid=4326),
        active_months=[2, 3, 4],
        external_refs={"gbif_key": 3033830},
    )
    media = _media(user, "anemone")
    media.exif = {"GPSLatitude": OBSERVED_LAT, "GPSLongitude": OBSERVED_LNG, "Model": "Pixel 8"}
    db_session.add_all(
        [
            UserProfile(user_id=user.id, username="ayse_demir", display_name="Ayşe Demir"),
            UserSettings(user_id=user.id, location_precision=LocationVisibility.GENERALIZED),
            species,
            media,
        ]
    )
    await db_session.flush()

    # Sensitive (endemic) species: the public point is the centre of the H3
    # resolution 6 cell around the raw GPS point; the user asked for a
    # generalised location anyway.
    observation = Observation(
        user_id=user.id,
        media_id=media.id,
        category_code="flower",
        user_suggested_species_id=species.id,
        raw_location=_point(OBSERVED_LNG, OBSERVED_LAT),
        coordinate_uncertainty_m=8.0,
        altitude_m=74.0,
        location_source=LocationSource.EXIF,
        is_location_sensitive=True,
        requested_location_visibility=LocationVisibility.GENERALIZED,
        location_visibility=LocationVisibility.GENERALIZED,
        generalized_grid_id=h3.str_to_int(cell),
        grid_resolution=SENSITIVE_H3_RESOLUTION,
        public_location=_point(cell_lng, cell_lat),
        observed_at=OBSERVED_AT,
        note="Spil eteklerinde bol miktarda anemon.",
    )
    db_session.add(observation)
    await db_session.flush()
    return ManisaScenario(user=user, species=species, media=media, observation=observation)


async def test_manisa_scenario_round_trips_with_defaults(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    db_session.expunge_all()

    user = await db_session.get_one(User, manisa.user.id)
    settings = await db_session.get_one(UserSettings, manisa.user.id)
    observation = await db_session.get_one(Observation, manisa.observation.id)
    species = await db_session.get_one(Species, manisa.species.id)

    assert user.is_active
    assert settings.language == "tr"
    assert settings.location_precision is LocationVisibility.GENERALIZED
    assert observation.status is ObservationStatus.PENDING
    assert observation.observed_at == OBSERVED_AT
    assert observation.verification_attempts == 0
    assert species.active_months == [2, 3, 4]
    assert species.external_refs == {"gbif_key": 3033830}


async def test_observation_lies_within_the_species_habitat(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    habitat = (
        sa.select(Species.habitat_polygon).where(Species.id == manisa.species.id).scalar_subquery()
    )
    inside = await db_session.scalar(
        sa.select(sa.func.ST_Contains(habitat, Observation.raw_location)).where(
            Observation.id == manisa.observation.id
        )
    )
    # Ankara is far outside the Aegean range.
    ankara = await db_session.scalar(
        sa.select(sa.func.ST_Contains(habitat, sa.func.ST_GeomFromText("POINT(32.85 39.93)", 4326)))
    )

    assert inside is True
    assert ankara is False


async def test_location_sensitivity_is_computed_by_the_database(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    others = {
        "Quercus coccifera": Species(
            scientific_name="Quercus coccifera",
            category_code="tree",
            iucn_status=IucnStatus.LEAST_CONCERN,
        ),
        # Not assessed by the IUCN: NULL status must still yield false, not NULL.
        "Ophrys sphegodes": Species(scientific_name="Ophrys sphegodes", category_code="flower"),
        "Testudo graeca": Species(
            scientific_name="Testudo graeca",
            category_code="animal",
            iucn_status=IucnStatus.VULNERABLE,
        ),
        "Cyclamen mirabile": Species(
            scientific_name="Cyclamen mirabile", category_code="flower", is_protected=True
        ),
    }
    db_session.add_all(others.values())
    await db_session.flush()

    rows = await db_session.execute(
        sa.select(Species.scientific_name, Species.is_location_sensitive).where(
            Species.scientific_name.in_([manisa.species.scientific_name, *others])
        )
    )

    assert dict(rows.all()) == {
        "Anemone coronaria": True,
        "Quercus coccifera": False,
        "Ophrys sphegodes": False,
        "Testudo graeca": True,
        "Cyclamen mirabile": True,
    }


async def test_sensitive_columns_raise_unless_explicitly_undeferred(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    db_session.expunge_all()
    observation = await db_session.get_one(Observation, manisa.observation.id)
    media = await db_session.get_one(MediaAsset, manisa.media.id)

    with pytest.raises(InvalidRequestError, match="raiseload"):
        _ = observation.raw_location
    with pytest.raises(InvalidRequestError, match="raiseload"):
        _ = observation.altitude_m
    with pytest.raises(InvalidRequestError, match="raiseload"):
        _ = media.exif

    observation = (
        await db_session.scalars(
            sa.select(Observation)
            .where(Observation.id == manisa.observation.id)
            .options(undefer(Observation.raw_location), undefer(Observation.altitude_m))
            .execution_options(populate_existing=True)
        )
    ).one()
    media = (
        await db_session.scalars(
            sa.select(MediaAsset)
            .where(MediaAsset.id == manisa.media.id)
            .options(undefer(MediaAsset.exif))
            .execution_options(populate_existing=True)
        )
    ).one()
    point = to_shape(observation.raw_location)

    assert (point.x, point.y) == pytest.approx((OBSERVED_LNG, OBSERVED_LAT))
    assert observation.altitude_m == 74.0
    assert observation.public_altitude_m is None
    assert media.exif is not None
    assert media.exif["GPSLatitude"] == OBSERVED_LAT


def test_only_location_revealing_columns_are_sensitive() -> None:
    sensitive = {
        f"{column.table.name}.{column.name}" for column in iter_sensitive_columns(metadata)
    }

    assert sensitive == {
        "observations.raw_location",
        "observations.altitude_m",
        "media_assets.exif",
    }


@pytest.fixture
def json_logging(settings: Settings) -> Iterator[Callable[[], None]]:
    """Enable the application's JSON logging inside a test body (see
    tests/unit/test_logging.py for why it cannot happen in the fixture)."""

    def enable() -> None:
        configure_logging(settings.model_copy(update={"log_json": True, "log_level": "INFO"}))

    yield enable
    root = logging.getLogger()
    for handler in list(root.handlers):
        if handler.get_name() == "circuif":
            root.removeHandler(handler)


async def test_database_errors_do_not_reveal_raw_coordinates(
    db_session: AsyncSession,
    manisa: ManisaScenario,
    json_logging: Callable[[], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Distinctive coordinates, so that any occurrence in the output is a leak.
    lat, lng = 38.612345, 27.430987
    raw_ewkt = f"SRID=4326;POINT({lng} {lat})"
    # How PostgreSQL prints the point inside "Failing row contains (...)".
    raw_ewkb_hex = await db_session.scalar(
        sa.select(sa.cast(sa.func.ST_GeomFromEWKT(raw_ewkt), sa.Text))
    )
    assert raw_ewkb_hex
    leaks = (str(lat), str(lng), raw_ewkb_hex, raw_ewkb_hex.lower(), "Failing row contains")

    media = _media(manisa.user, "leak-probe")
    db_session.add(media)
    await db_session.flush()
    cell = h3.latlng_to_cell(lat, lng, SENSITIVE_H3_RESOLUTION)
    cell_lat, cell_lng = h3.cell_to_latlng(cell)
    constraint = "ck_observations_public_location_matches_visibility"
    with pytest.raises(IntegrityError, match=constraint) as caught:
        async with db_session.begin_nested():
            # Hidden location with a public point: violates exactly one CHECK.
            db_session.add(
                Observation(
                    user_id=manisa.user.id,
                    media_id=media.id,
                    raw_location=_point(lng, lat),
                    altitude_m=1517.0,
                    location_source=LocationSource.DEVICE_GPS,
                    is_location_sensitive=True,
                    requested_location_visibility=LocationVisibility.HIDDEN,
                    location_visibility=LocationVisibility.HIDDEN,
                    generalized_grid_id=h3.str_to_int(cell),
                    grid_resolution=SENSITIVE_H3_RESOLUTION,
                    public_location=_point(cell_lng, cell_lat),
                    observed_at=OBSERVED_AT,
                )
            )
    error = caught.value

    json_logging()
    structlog.get_logger("circuif.tests").error("unhandled_exception", exc_info=error)
    logging.getLogger("celery.app.trace").error(
        "Task %s raised unexpected: %r", "observations.verify", error, exc_info=error
    )
    logged = capsys.readouterr().out
    rendered = "".join(traceback.format_exception(error))

    for text in (str(error), rendered, logged):
        assert [leak for leak in leaks if leak in text] == []
    assert "parameters hidden" in str(error)
    # Still diagnosable: the constraint is in the message and on the driver error.
    assert logged.count(constraint) >= 2
    driver_error = error.orig.__cause__ if error.orig is not None else None
    assert getattr(driver_error, "constraint_name", None) == constraint
    assert getattr(driver_error, "detail", "missing") is None


async def test_driver_errors_quoting_a_value_are_redacted(db_session: AsyncSession) -> None:
    # Computed, so that the traceback's source lines do not contain it.
    longitude = 27 + 431 / 1000
    # asyncpg rejects the float client-side and quotes it in its message.
    with pytest.raises(DBAPIError, match="invalid input for query argument") as caught:
        async with db_session.begin_nested():
            await db_session.execute(sa.text("SELECT CAST(:value AS text)"), {"value": longitude})
    rendered = "".join(traceback.format_exception(caught.value))

    assert str(longitude) not in str(caught.value)
    assert str(longitude) not in rendered


async def test_sensitive_observations_stay_generalized(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    observation_id = manisa.observation.id
    constraint = "ck_observations_sensitive_location_generalized"
    finer_cell = h3.cell_to_children(
        h3.int_to_str(manisa.observation.generalized_grid_id), USER_GENERALIZED_H3_RESOLUTION
    )[0]

    # Even if the user had asked for it, an exact location stays impossible ...
    async with violates(db_session, constraint):
        await db_session.execute(
            _update_observation(
                observation_id,
                requested_location_visibility=LocationVisibility.EXACT,
                location_visibility=LocationVisibility.EXACT,
            )
        )
    # ... and so does a cell finer than resolution 6.
    async with violates(db_session, constraint):
        await db_session.execute(
            _update_observation(
                observation_id,
                generalized_grid_id=h3.str_to_int(finer_cell),
                grid_resolution=USER_GENERALIZED_H3_RESOLUTION,
            )
        )

    # Once the species is known not to be sensitive, the user's choice applies.
    await db_session.execute(
        _update_observation(
            observation_id,
            is_location_sensitive=False,
            requested_location_visibility=LocationVisibility.EXACT,
            location_visibility=LocationVisibility.EXACT,
            public_location=_point(OBSERVED_LNG, OBSERVED_LAT),
            public_altitude_m=74.0,
            generalized_grid_id=h3.str_to_int(finer_cell),
            grid_resolution=USER_GENERALIZED_H3_RESOLUTION,
        )
    )


async def test_effective_visibility_never_exposes_more_than_requested(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    observation_id = manisa.observation.id
    constraint = "ck_observations_visibility_honours_request"

    # Requested hidden, still generalised: more exposure than asked for.
    async with violates(db_session, constraint):
        await db_session.execute(
            _update_observation(
                observation_id, requested_location_visibility=LocationVisibility.HIDDEN
            )
        )

    await db_session.execute(
        _update_observation(
            observation_id,
            requested_location_visibility=LocationVisibility.HIDDEN,
            location_visibility=LocationVisibility.HIDDEN,
            public_location=None,
        )
    )
    # The platform may still hide more than requested.
    await db_session.execute(
        _update_observation(
            observation_id, requested_location_visibility=LocationVisibility.GENERALIZED
        )
    )


async def test_public_altitude_only_for_exact_locations(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    async with violates(db_session, "ck_observations_public_altitude_only_when_exact"):
        await db_session.execute(_update_observation(manisa.observation.id, public_altitude_m=74.0))


async def test_stored_h3_indexes_match_their_resolution(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    observation_id = manisa.observation.id
    cell = h3.int_to_str(manisa.observation.generalized_grid_id)
    constraint = "ck_observations_grid_id_matches_resolution"

    # A resolution 7 cell declared as resolution 6.
    child = h3.cell_to_children(cell, USER_GENERALIZED_H3_RESOLUTION)[0]
    async with violates(db_session, constraint):
        await db_session.execute(
            _update_observation(observation_id, generalized_grid_id=h3.str_to_int(child))
        )
    # Vertex and directed-edge indexes carry the right resolution but are no cells.
    for not_a_cell in (h3.cell_to_vertex(cell, 0), h3.origin_to_directed_edges(cell)[0]):
        async with violates(db_session, constraint):
            await db_session.execute(
                _update_observation(observation_id, generalized_grid_id=h3.str_to_int(not_a_cell))
            )

    neighbour = h3.grid_ring(cell, 1)[0]
    await db_session.execute(
        _update_observation(observation_id, generalized_grid_id=h3.str_to_int(neighbour))
    )


@pytest.mark.parametrize("resolution", range(16))
async def test_h3_check_accepts_cells_of_every_resolution(
    db_session: AsyncSession, resolution: int
) -> None:
    cell = h3.str_to_int(h3.latlng_to_cell(OBSERVED_LAT, OBSERVED_LNG, resolution))
    other_resolution = (resolution + 1) % 16
    expression = sa.text(f"SELECT {h3_cell_at_resolution_sql(':cell', ':resolution')}").bindparams(
        sa.bindparam("cell", type_=sa.BigInteger), sa.bindparam("resolution", type_=sa.SmallInteger)
    )

    matches = await db_session.scalar(expression, {"cell": cell, "resolution": resolution})
    mismatches = await db_session.scalar(expression, {"cell": cell, "resolution": other_resolution})

    assert matches is True
    assert mismatches is False


async def test_observation_status_constraints(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    observation_id = manisa.observation.id

    async with violates(db_session, "ck_observations_verified_has_species"):
        await db_session.execute(
            _update_observation(observation_id, status=ObservationStatus.VERIFIED)
        )
    async with violates(db_session, "ck_observations_rejected_has_reason"):
        await db_session.execute(
            _update_observation(observation_id, status=ObservationStatus.REJECTED)
        )

    await db_session.execute(
        _update_observation(
            observation_id,
            status=ObservationStatus.VERIFIED,
            species_id=manisa.species.id,
            verification_method=VerificationMethod.AUTOMATIC,
            confidence_score=0.93,
            verified_at=sa.func.now(),
        )
    )
    await db_session.execute(
        _update_observation(
            observation_id,
            status=ObservationStatus.REJECTED,
            rejection_reason=RejectionReason.OUT_OF_RANGE,
        )
    )


async def test_public_location_follows_location_visibility(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    observation_id = manisa.observation.id
    constraint = "ck_observations_public_location_matches_visibility"

    async with violates(db_session, constraint):
        await db_session.execute(
            _update_observation(observation_id, location_visibility=LocationVisibility.HIDDEN)
        )
    async with violates(db_session, constraint):
        await db_session.execute(_update_observation(observation_id, public_location=None))

    await db_session.execute(
        _update_observation(
            observation_id, location_visibility=LocationVisibility.HIDDEN, public_location=None
        )
    )


async def test_account_tombstones_are_anonymised(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    async with violates(db_session, "ck_users_deleted_users_are_anonymized"):
        tombstone = _user("still.identifiable")
        tombstone.status = UserStatus.DELETED
        db_session.add(tombstone)
    async with violates(db_session, "ck_users_live_users_have_credentials"):
        db_session.add(User(email=None, password_hash=None))
    # KVKK: accounts are anonymised, never hard-deleted while observations exist.
    async with violates(db_session, "fk_observations_user_id_users"):
        await db_session.execute(
            sa.delete(User)
            .where(User.id == manisa.user.id)
            .execution_options(synchronize_session=False)
        )

    await db_session.execute(
        sa.update(User)
        .where(User.id == manisa.user.id)
        .values(status=UserStatus.DELETED, email=None, password_hash=None, deleted_at=sa.func.now())
        .execution_options(synchronize_session=False)
    )
    owner_id = await db_session.scalar(
        sa.select(Observation.user_id).where(Observation.id == manisa.observation.id)
    )

    assert owner_id == manisa.user.id


async def test_users_cannot_follow_themselves(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    async with violates(db_session, "ck_follows_no_self_follow"):
        db_session.add(
            Follow(
                follower_id=manisa.user.id,
                followee_id=manisa.user.id,
                accepted_at=datetime.now(UTC),
            )
        )


async def test_bookmark_targets_exactly_one_item(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    post = Post(author_id=manisa.user.id, kind=PostKind.NOTE, body="Manisa'da bahar.")
    db_session.add(post)
    await db_session.flush()
    user_id = manisa.user.id

    async with violates(db_session, "ck_bookmarks_exactly_one_target"):
        db_session.add(Bookmark(user_id=user_id))
    async with violates(db_session, "ck_bookmarks_exactly_one_target"):
        db_session.add(Bookmark(user_id=user_id, post_id=post.id, species_id=manisa.species.id))

    db_session.add_all(
        [
            Bookmark(user_id=user_id, post_id=post.id),
            Bookmark(user_id=user_id, species_id=manisa.species.id),
        ]
    )
    await db_session.flush()


async def test_conversation_pair_is_stored_ordered(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    other = _user("mehmet.kaya")
    db_session.add(other)
    await db_session.flush()
    low, high = sorted([manisa.user.id, other.id])

    async with violates(db_session, "ck_dm_conversations_ordered_pair"):
        db_session.add(DmConversation(user_low_id=high, user_high_id=low))

    # Opening a conversation is an idempotent upsert on the ordered pair.
    open_conversation = (
        pg_insert(DmConversation)
        .values(user_low_id=low, user_high_id=high)
        .on_conflict_do_nothing(index_elements=["user_low_id", "user_high_id"])
        .returning(DmConversation.id)
    )
    first = (await db_session.execute(open_conversation)).scalar_one_or_none()
    second = (await db_session.execute(open_conversation)).scalar_one_or_none()

    assert first is not None
    assert second is None


async def test_concurrent_observation_updates_are_detected(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    observation = manisa.observation
    assert observation.version_id == 1

    observation.status = ObservationStatus.EXPERT_REVIEW
    await db_session.flush()
    assert observation.version_id == 2

    # Simulates another expert's decision committed in the meantime.
    await db_session.execute(
        sa.text("UPDATE observations SET version_id = version_id + 1 WHERE id = :id"),
        {"id": observation.id},
    )
    with pytest.raises(StaleDataError):
        async with db_session.begin_nested():
            observation.status = ObservationStatus.REJECTED
            observation.rejection_reason = RejectionReason.MISIDENTIFIED


async def test_outbox_event_and_idempotent_consumption(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    event = OutboxEvent(
        aggregate_type="observation",
        aggregate_id=str(manisa.observation.id),
        event_type="observation.submitted",
        payload={"observation_id": str(manisa.observation.id), "user_id": str(manisa.user.id)},
        headers={"correlation_id": str(uuid.uuid4())},
    )
    db_session.add(event)
    await db_session.flush()

    due = await db_session.scalars(
        sa.select(OutboxEvent.id)
        .where(
            OutboxEvent.status == OutboxStatus.PENDING, OutboxEvent.available_at <= sa.func.now()
        )
        .order_by(OutboxEvent.available_at)
    )
    assert event.id in set(due)

    def mark_processed(consumer: str) -> sa.Insert:
        return (
            pg_insert(ProcessedEvent)
            .values(consumer=consumer, event_id=event.id)
            .on_conflict_do_nothing(index_elements=["consumer", "event_id"])
            .returning(ProcessedEvent.event_id)
        )

    first = (await db_session.execute(mark_processed("journal"))).scalar_one_or_none()
    redelivery = (await db_session.execute(mark_processed("journal"))).scalar_one_or_none()
    other_consumer = (await db_session.execute(mark_processed("heatmap"))).scalar_one_or_none()

    assert first == event.id
    assert redelivery is None
    assert other_consumer == event.id


async def test_embeddings_are_ranked_by_cosine_distance(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    def vector(*leading: float) -> list[float]:
        return [*leading, *[0.0] * (EMBEDDING_DIM - len(leading))]

    candidates = {
        "same": vector(1.0),
        "similar": vector(0.8, 0.6),  # cosine similarity 0.8
        "unrelated": vector(0.0, 1.0),  # orthogonal
    }
    media_ids: dict[uuid.UUID, str] = {}
    for name, embedding in candidates.items():
        media = _media(manisa.user, name)
        db_session.add(media)
        await db_session.flush()
        db_session.add_all(
            [
                MediaEmbedding(
                    media_id=media.id,
                    model_version=EMBEDDING_MODEL_VERSION,
                    model_name="clip",
                    embedding=embedding,
                ),
                # Another model's vector for the same image: never compared.
                MediaEmbedding(
                    media_id=media.id, model_version="v0", model_name="old", embedding=vector(1.0)
                ),
            ]
        )
        media_ids[media.id] = name
    await db_session.flush()

    distance = MediaEmbedding.embedding.cosine_distance(vector(1.0))
    rows = await db_session.execute(
        sa.select(MediaEmbedding.media_id, distance)
        .where(embedding_version_clause())
        .order_by(distance)
    )
    ranking = [(media_ids[media_id], value) for media_id, value in rows]

    assert [name for name, _ in ranking] == ["same", "similar", "unrelated"]
    assert [value for _, value in ranking] == pytest.approx([0.0, 0.2, 1.0], abs=1e-6)


async def test_heatmap_cell_upsert_with_h3_index(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    cell = h3.latlng_to_cell(OBSERVED_LAT, OBSERVED_LNG, SENSITIVE_H3_RESOLUTION)
    h3_index = h3.str_to_int(cell)
    assert 0 < h3_index < 2**63  # fits a signed BIGINT

    new_cell = pg_insert(HeatmapCell).values(
        resolution=SENSITIVE_H3_RESOLUTION,
        h3_index=h3_index,
        species_id=manisa.species.id,
        month=OBSERVED_AT.month,
        category_code="flower",
        is_sensitive=True,
        observation_count=1,
        last_observed_at=OBSERVED_AT,
    )
    upsert = new_cell.on_conflict_do_update(
        index_elements=["resolution", "h3_index", "species_id", "month"],
        set_={
            "observation_count": HeatmapCell.observation_count + 1,
            "last_observed_at": sa.func.greatest(
                HeatmapCell.last_observed_at, new_cell.excluded.last_observed_at
            ),
            "updated_at": sa.func.now(),
        },
    ).returning(HeatmapCell.h3_index, HeatmapCell.observation_count)

    first = (await db_session.execute(upsert)).one()
    second = (await db_session.execute(upsert)).one()
    grid_id = await db_session.scalar(
        sa.select(Observation.generalized_grid_id).where(Observation.id == manisa.observation.id)
    )

    assert tuple(first) == (h3_index, 1)
    assert tuple(second) == (h3_index, 2)
    assert h3.int_to_str(second.h3_index) == cell
    assert grid_id == h3_index


async def test_similarity_search_uses_the_partial_index_of_its_model_version(
    db_session: AsyncSession,
) -> None:
    probe = "[" + ",".join(["1"] + ["0"] * (EMBEDDING_DIM - 1)) + "]"

    async def plan(where: str) -> str:
        # EXPLAIN takes no bind parameters for the predicate under test: it
        # must be inlined exactly as the application sends it.
        query = (
            f"EXPLAIN SELECT media_id FROM media_embeddings WHERE {where} "  # noqa: S608
            "ORDER BY embedding <=> CAST(:probe AS vector) LIMIT 10"
        )
        rows = await db_session.scalars(sa.text(query), {"probe": probe})
        return "\n".join(rows)

    # The clause renders the version as a literal, which is what lets the
    # planner prove the partial index predicate.
    where = str(
        embedding_version_clause().compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert where == f"media_embeddings.model_version = '{EMBEDDING_MODEL_VERSION}'"

    await db_session.execute(sa.text("SET LOCAL enable_seqscan = off"))
    current = await plan(where)
    other = await plan("media_embeddings.model_version = 'v0'")

    assert f"ix_media_embeddings_{EMBEDDING_MODEL_VERSION}_hnsw" in current
    assert f"ix_media_embeddings_{EMBEDDING_MODEL_VERSION}_hnsw" not in other


async def test_heatmap_cells_respect_h3_resolution_and_sensitivity(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    def cell_row(resolution: int, *, declared: int | None = None, sensitive: bool) -> sa.Insert:
        cell = h3.latlng_to_cell(OBSERVED_LAT, OBSERVED_LNG, resolution)
        return sa.insert(HeatmapCell).values(
            resolution=resolution if declared is None else declared,
            h3_index=h3.str_to_int(cell),
            species_id=manisa.species.id,
            month=OBSERVED_AT.month,
            category_code="flower",
            is_sensitive=sensitive,
            observation_count=1,
        )

    async with violates(db_session, "ck_heatmap_cells_sensitive_resolution_limit"):
        await db_session.execute(cell_row(USER_GENERALIZED_H3_RESOLUTION, sensitive=True))
    async with violates(db_session, "ck_heatmap_cells_h3_index_matches_resolution"):
        await db_session.execute(
            cell_row(USER_GENERALIZED_H3_RESOLUTION, declared=8, sensitive=False)
        )

    await db_session.execute(cell_row(SENSITIVE_H3_RESOLUTION, sensitive=True))
    await db_session.execute(cell_row(USER_GENERALIZED_H3_RESOLUTION, sensitive=False))


async def test_server_generated_values_are_loaded_after_update(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    species = Species(scientific_name="Ophrys apifera", category_code="flower")
    db_session.add(species)
    await db_session.commit()
    assert species.is_location_sensitive is False

    observation = manisa.observation
    observation.note = "Spil eteklerinde yeni çiçekler."
    species.is_protected = True
    await db_session.commit()

    # Fetched with UPDATE ... RETURNING; with the attributes expired instead,
    # reading them would need implicit I/O, which raises MissingGreenlet.
    assert {"updated_at", "version_id"}.isdisjoint(sa.inspect(observation).unloaded)
    assert "is_location_sensitive" not in sa.inspect(species).unloaded
    assert isinstance(observation.updated_at, datetime)
    assert observation.version_id == 2
    assert species.is_location_sensitive is True


async def test_jsonb_changes_persist_as_documented(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    preferences = await db_session.get_one(UserSettings, manisa.user.id)

    async def stored() -> object:
        return await db_session.scalar(
            sa.select(UserSettings.notification_preferences).where(
                UserSettings.user_id == manisa.user.id
            )
        )

    # The convention: assign a new value.
    preferences.notification_preferences = {
        **preferences.notification_preferences,
        "post_liked": {"push": False, "email": False},
    }
    await db_session.commit()
    assert await stored() == {"post_liked": {"push": False, "email": False}}

    # Safety net: in-place changes of top-level keys are tracked too.
    preferences.notification_preferences["comment_added"] = {"push": True}
    await db_session.commit()
    assert await stored() == {
        "post_liked": {"push": False, "email": False},
        "comment_added": {"push": True},
    }

    # Nested in-place changes are not tracked (documented limitation) ...
    preferences.notification_preferences["post_liked"]["push"] = True
    await db_session.commit()
    assert await stored() == {
        "post_liked": {"push": False, "email": False},
        "comment_added": {"push": True},
    }
    # ... unless flagged explicitly.
    flag_modified(preferences, "notification_preferences")
    await db_session.commit()
    assert await stored() == {
        "post_liked": {"push": True, "email": False},
        "comment_added": {"push": True},
    }


def test_every_jsonb_column_tracks_top_level_changes() -> None:
    jsonb_columns = [
        column
        for table in metadata.tables.values()
        for column in table.columns
        if isinstance(column.type, JSONB)
    ]

    assert jsonb_columns
    assert [str(column) for column in jsonb_columns if column.type is not JSONB_DICT] == []


async def test_verification_logs_keep_the_pipeline_step_order(
    db_session: AsyncSession, manisa: ManisaScenario
) -> None:
    observation_id = manisa.observation.id

    def log(attempt: int, seq: int, step: VerificationStep) -> VerificationLog:
        return VerificationLog(
            observation_id=observation_id,
            attempt=attempt,
            seq=seq,
            step=step,
            rule_name=step.value,
            rule_version="1.0",
            outcome=StepOutcome.PASSED,
        )

    # Inserted (and therefore id-ordered) differently from the pipeline order.
    db_session.add_all(
        [
            log(2, 1, VerificationStep.AGGREGATE),
            log(1, 1, VerificationStep.VISUAL_RECOGNITION),
            log(2, 0, VerificationStep.DUPLICATE_CHECK),
            log(1, 0, VerificationStep.DUPLICATE_CHECK),
        ]
    )
    await db_session.flush()

    async with violates(db_session, "uq_verification_logs_observation_id_attempt_seq"):
        db_session.add(log(1, 1, VerificationStep.HABITAT_MATCH))

    observation = (
        await db_session.scalars(
            sa.select(Observation)
            .where(Observation.id == observation_id)
            .options(selectinload(Observation.verification_logs))
            .execution_options(populate_existing=True)
        )
    ).one()

    assert [(row.attempt, row.seq, row.step) for row in observation.verification_logs] == [
        (1, 0, VerificationStep.DUPLICATE_CHECK),
        (1, 1, VerificationStep.VISUAL_RECOGNITION),
        (2, 0, VerificationStep.DUPLICATE_CHECK),
        (2, 1, VerificationStep.AGGREGATE),
    ]


async def test_contest_categories_are_category_foreign_keys(db_session: AsyncSession) -> None:
    starts_at = datetime(2027, 4, 1, tzinfo=UTC)
    contest = Contest(
        slug="ege-bahar-2027",
        title="Ege'de Bahar",
        scoring_rule=ContestScoring.UNIQUE_SPECIES,
        starts_at=starts_at,
        ends_at=starts_at + timedelta(days=30),
        categories=[ContestCategory(category_code="flower"), ContestCategory(category_code="tree")],
    )
    db_session.add(contest)
    await db_session.flush()

    async def codes() -> list[str]:
        result = await db_session.scalars(
            sa.select(ContestCategory.category_code)
            .where(ContestCategory.contest_id == contest.id)
            .order_by(ContestCategory.category_code)
        )
        return list(result)

    async with violates(db_session, "fk_contest_categories_category_code_taxon_categories"):
        db_session.add(ContestCategory(contest_id=contest.id, category_code="fungus"))

    # Renaming a category code reaches the contest like every other reference.
    await db_session.execute(
        sa.update(TaxonCategory).where(TaxonCategory.code == "tree").values(code="trees")
    )
    assert await codes() == ["flower", "trees"]
    async with violates(db_session, "fk_contest_categories_category_code_taxon_categories"):
        await db_session.execute(sa.delete(TaxonCategory).where(TaxonCategory.code == "trees"))

    await db_session.execute(
        sa.delete(Contest)
        .where(Contest.id == contest.id)
        .execution_options(synchronize_session=False)
    )
    assert await codes() == []
