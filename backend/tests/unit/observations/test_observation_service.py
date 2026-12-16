"""Pure parts of the observations service: time window, insertion, location
serialisation, conflict detection, soft deletion and error codes."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, cast

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import GeoSettings
from app.core.db import violated_constraint
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.errors import AppError
from app.events.events import ObservationDeleted, ObservationSubmitted
from app.events.models import OutboxEvent
from app.modules.observations import service
from app.modules.observations.enums import LocationSource, ObservationStatus
from app.modules.observations.geo import cell_center, cell_to_str, generalize_location, point_wkb
from app.modules.observations.models import Observation
from app.modules.observations.service import (
    OBSERVED_AT_MAX_AHEAD,
    OBSERVED_AT_MIN,
    InvalidObservedAtError,
    PreparedSubmission,
    SubmissionInput,
)

LATITUDE = 38.6101
LONGITUDE = 27.4512
ALTITUDE = 1043.7
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


class RecordingSession:
    """Stand-in for ``AsyncSession.add`` (the code under test only adds objects)."""

    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, instance: Any) -> None:
        self.added.append(instance)


def _input(**overrides: Any) -> SubmissionInput:
    values: dict[str, Any] = {
        "media_id": uuid.uuid4(),
        "latitude": LATITUDE,
        "longitude": LONGITUDE,
        "altitude_m": ALTITUDE,
        "coordinate_uncertainty_m": 5.0,
        "location_source": LocationSource.EXIF,
        "observed_at": datetime(2026, 4, 12, 9, 30, tzinfo=UTC),
        "category_code": "flower",
        "suggested_species_id": None,
        "note": "not",
        "visibility": ContentVisibility.PUBLIC,
        "location_visibility": None,
    }
    values.update(overrides)
    return SubmissionInput(**values)


def _prepared(
    *, requested: LocationVisibility, is_sensitive: bool, **overrides: Any
) -> PreparedSubmission:
    data = _input(**overrides)
    return PreparedSubmission(
        data=data,
        observed_at=data.observed_at,
        suggested_species=None,
        category_code=data.category_code,
        is_location_sensitive=is_sensitive,
        requested_location_visibility=requested,
        location=generalize_location(
            latitude=data.latitude,
            longitude=data.longitude,
            altitude_m=data.altitude_m,
            requested=requested,
            is_sensitive=is_sensitive,
            geo=GeoSettings(),
        ),
    )


# --- observed_at ----------------------------------------------------------------


def test_the_window_boundaries_are_inclusive() -> None:
    assert service.check_observed_at(NOW + OBSERVED_AT_MAX_AHEAD, now=NOW) == (
        NOW + OBSERVED_AT_MAX_AHEAD
    )
    assert service.check_observed_at(OBSERVED_AT_MIN, now=NOW) == OBSERVED_AT_MIN


@pytest.mark.parametrize(
    "moment",
    [
        NOW + OBSERVED_AT_MAX_AHEAD + timedelta(microseconds=1),
        OBSERVED_AT_MIN - timedelta(microseconds=1),
        datetime(1066, 10, 14, tzinfo=UTC),
        datetime(2026, 4, 12, 9, 30),  # noqa: DTZ001 - naive on purpose
    ],
)
def test_times_outside_the_window_are_rejected(moment: datetime) -> None:
    with pytest.raises(InvalidObservedAtError):
        service.check_observed_at(moment, now=NOW)


def test_the_time_is_converted_to_utc() -> None:
    istanbul = timezone(timedelta(hours=3))
    result = service.check_observed_at(datetime(2026, 4, 12, 12, 30, tzinfo=istanbul), now=NOW)

    assert result == datetime(2026, 4, 12, 9, 30, tzinfo=UTC)
    assert result.tzinfo is UTC


# --- new_observation / add_submission -------------------------------------------


def test_a_new_observation_is_pending_with_the_generalised_location() -> None:
    prepared = _prepared(requested=LocationVisibility.EXACT, is_sensitive=True)
    user_id = uuid.uuid4()

    observation = service.new_observation(prepared, user_id=user_id)

    location = prepared.location
    assert observation.status is ObservationStatus.PENDING
    assert observation.user_id == user_id
    assert observation.media_id == prepared.data.media_id
    assert observation.is_location_sensitive is True
    assert observation.requested_location_visibility is LocationVisibility.EXACT
    assert observation.location_visibility is LocationVisibility.GENERALIZED
    assert observation.generalized_grid_id == location.grid_id
    assert observation.grid_resolution == 6
    assert observation.public_altitude_m is None
    assert observation.altitude_m == ALTITUDE
    assert observation.raw_location is not None
    assert observation.public_location is not None
    assert observation.observed_at == prepared.observed_at
    assert observation.category_code == "flower"
    assert observation.note == "not"
    assert observation.id is not None


def test_a_hidden_location_has_no_public_point() -> None:
    prepared = _prepared(requested=LocationVisibility.HIDDEN, is_sensitive=False)

    observation = service.new_observation(prepared, user_id=uuid.uuid4())

    assert observation.location_visibility is LocationVisibility.HIDDEN
    assert observation.public_location is None
    assert observation.public_altitude_m is None
    assert observation.grid_resolution == 7


def test_add_submission_records_the_submitted_event_in_the_same_unit_of_work() -> None:
    recording = RecordingSession()
    prepared = _prepared(requested=LocationVisibility.EXACT, is_sensitive=False)
    user_id = uuid.uuid4()

    observation = service.add_submission(cast(AsyncSession, recording), prepared, user_id=user_id)

    stored, event = recording.added
    assert stored is observation
    assert isinstance(event, OutboxEvent)
    assert event.event_type == ObservationSubmitted.event_type
    assert event.aggregate_id == str(observation.id)
    assert event.payload == {
        "observation_id": str(observation.id),
        "user_id": str(user_id),
        "media_id": str(prepared.data.media_id),
    }


def test_the_submission_input_repr_hides_the_raw_position() -> None:
    text = repr(_input())

    assert str(LATITUDE) not in text
    assert str(LONGITUDE) not in text
    assert str(ALTITUDE) not in text
    assert "location=" not in repr(_prepared(requested=LocationVisibility.EXACT, is_sensitive=True))


# --- public_location ------------------------------------------------------------


def _stored(requested: LocationVisibility, *, is_sensitive: bool) -> Observation:
    return service.new_observation(
        _prepared(requested=requested, is_sensitive=is_sensitive), user_id=uuid.uuid4()
    )


def test_an_exact_location_is_the_point_with_altitude_and_cell() -> None:
    observation = _stored(LocationVisibility.EXACT, is_sensitive=False)

    location = service.public_location(observation)

    assert location.visibility is LocationVisibility.EXACT
    assert (location.latitude, location.longitude) == (LATITUDE, LONGITUDE)
    assert location.public_altitude_m == ALTITUDE
    assert location.cell == cell_to_str(observation.generalized_grid_id)
    assert location.cell_resolution == 7


@pytest.mark.parametrize(("is_sensitive", "resolution"), [(True, 6), (False, 7)])
def test_a_generalised_location_is_the_cell_centre(is_sensitive: bool, resolution: int) -> None:
    observation = _stored(LocationVisibility.GENERALIZED, is_sensitive=is_sensitive)

    location = service.public_location(observation)

    assert location.visibility is LocationVisibility.GENERALIZED
    assert (location.latitude, location.longitude) == cell_center(observation.generalized_grid_id)
    assert location.public_altitude_m is None
    assert location.cell_resolution == resolution


def test_a_hidden_location_reveals_neither_point_nor_cell() -> None:
    observation = _stored(LocationVisibility.HIDDEN, is_sensitive=True)

    location = service.public_location(observation)

    assert location == service.PublicLocation(
        LocationVisibility.HIDDEN, None, None, None, None, None
    )


def test_a_public_altitude_is_only_shown_for_exact_locations() -> None:
    observation = _stored(LocationVisibility.GENERALIZED, is_sensitive=False)
    # Defence in depth: even a stray value (the CHECK forbids it) is not shown.
    observation.public_altitude_m = ALTITUDE

    assert service.public_location(observation).public_altitude_m is None


def test_a_missing_public_point_is_treated_as_hidden() -> None:
    observation = _stored(LocationVisibility.GENERALIZED, is_sensitive=False)
    observation.public_location = None

    assert service.public_location(observation).cell is None


def test_public_location_reads_the_stored_public_point_only() -> None:
    observation = _stored(LocationVisibility.EXACT, is_sensitive=False)
    observation.public_location = point_wkb(40.0, 30.0)

    location = service.public_location(observation)

    assert (location.latitude, location.longitude) == (40.0, 30.0)


# --- Conflict detection ---------------------------------------------------------


class _DriverError(Exception):
    def __init__(self, constraint_name: str | None) -> None:
        super().__init__("duplicate key value violates unique constraint")
        self.constraint_name = constraint_name


def _integrity_error(orig: BaseException) -> IntegrityError:
    return IntegrityError("INSERT INTO observations ...", {}, orig)


def test_the_media_unique_violation_is_recognised_through_the_cause_chain() -> None:
    adapter_error = RuntimeError("adapter")
    adapter_error.__cause__ = _DriverError(service.MEDIA_UNIQUE_CONSTRAINT)

    assert service.is_media_conflict(_integrity_error(adapter_error))
    assert violated_constraint(_integrity_error(adapter_error)) == ("uq_observations_media_id")


@pytest.mark.parametrize(
    "orig",
    [_DriverError("fk_observations_category_code_taxon_categories"), _DriverError(None)],
)
def test_other_integrity_errors_are_not_media_conflicts(orig: BaseException) -> None:
    assert not service.is_media_conflict(_integrity_error(orig))


def test_a_cyclic_cause_chain_terminates() -> None:
    first = RuntimeError("first")
    second = RuntimeError("second")
    first.__cause__ = second
    second.__cause__ = first

    assert not service.is_media_conflict(_integrity_error(first))


def test_the_media_conflict_is_found_on_a_context_beside_a_nameless_cause() -> None:
    # The adapter error carries an explicit cause that names nothing and the
    # database's error as its implicit context: both links are searched, so a
    # concurrent second submission of one upload is still answered with the
    # winner's observation instead of a 500.
    adapter_error = RuntimeError("adapter")
    adapter_error.__cause__ = RuntimeError("translated")
    adapter_error.__context__ = _DriverError(service.MEDIA_UNIQUE_CONSTRAINT)

    assert service.is_media_conflict(_integrity_error(adapter_error))


# --- Soft deletion --------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "was_verified"),
    [(ObservationStatus.VERIFIED, True), (ObservationStatus.EXPERT_REVIEW, False)],
)
def test_soft_delete_marks_the_row_and_records_the_event(
    status: ObservationStatus, was_verified: bool
) -> None:
    recording = RecordingSession()
    observation = _stored(LocationVisibility.EXACT, is_sensitive=True)
    observation.status = status

    assert service.soft_delete(cast(AsyncSession, recording), observation, now=NOW) is True

    assert observation.deleted_at == NOW
    (event,) = recording.added
    assert event.event_type == ObservationDeleted.event_type
    assert event.payload == {
        "observation_id": str(observation.id),
        "user_id": str(observation.user_id),
        "was_verified": was_verified,
    }


def test_soft_deleting_a_deleted_observation_changes_nothing() -> None:
    recording = RecordingSession()
    observation = _stored(LocationVisibility.EXACT, is_sensitive=True)
    earlier = NOW - timedelta(days=1)
    observation.deleted_at = earlier

    assert service.soft_delete(cast(AsyncSession, recording), observation, now=NOW) is False

    assert observation.deleted_at == earlier
    assert recording.added == []


# --- Errors ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "status_code", "code"),
    [
        (service.ObservationNotFoundError, 404, "observation_not_found"),
        (service.UnknownCategoryError, 422, "unknown_category"),
        (service.UnknownSpeciesError, 422, "unknown_species"),
        (service.SpeciesCategoryMismatchError, 422, "species_category_mismatch"),
        (service.InvalidObservedAtError, 422, "invalid_observed_at"),
        (service.MediaAlreadyUsedError, 409, "media_already_used"),
    ],
)
def test_error_codes_are_stable(error: type[AppError], status_code: int, code: str) -> None:
    instance = error()

    assert instance.status_code == status_code
    assert instance.code == code
