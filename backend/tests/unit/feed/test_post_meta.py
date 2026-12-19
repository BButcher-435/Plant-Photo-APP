"""``feed:post`` hash encoding, metadata built from projection facts, post states.

Phase 4: hashes carry the post's revision and no engagement counters
(rankings read them from PostgreSQL); the stored visibility is the
effective one; posts are publishable, transient (dropped) or permanently
gone (tombstoned).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.enums import ContentVisibility, LocationVisibility
from app.core.geo import PublicPoint
from app.modules.feed.service import (
    PostState,
    effective_visibility,
    is_publishable,
    post_meta,
    post_state,
    tombstone_of,
    verification_confidence,
)
from app.modules.feed.timeline import (
    TOMBSTONE_FIELDS,
    PostMeta,
    created_ms,
    from_created_ms,
    tombstone_fields,
)
from app.modules.observations.enums import ObservationStatus, VerificationMethod
from app.modules.observations.service import ObservationCard, ProjectionFacts, PublicLocation
from app.modules.social.enums import PostKind
from app.modules.social.service import PostRow
from app.modules.species.service import RarityFacts

POST = uuid.UUID("0190a000-0000-7000-8000-0000000000a1")
AUTHOR = uuid.UUID("0190a000-0000-7000-8000-0000000000a2")
OBSERVATION = uuid.UUID("0190a000-0000-7000-8000-0000000000a3")
SPECIES = uuid.UUID("0190a000-0000-7000-8000-0000000000a4")
MEDIA = uuid.UUID("0190a000-0000-7000-8000-0000000000a5")
CREATED = datetime(2026, 5, 10, 12, 0, 0, 123000, tzinfo=UTC)


def _meta(**overrides: Any) -> PostMeta:
    values: dict[str, Any] = {
        "post_id": POST,
        "author_id": AUTHOR,
        "kind": PostKind.OBSERVATION,
        "observation_id": OBSERVATION,
        "created_ms": created_ms(CREATED),
        "visibility": ContentVisibility.PUBLIC,
        "species_id": SPECIES,
        "rarity": 0.8,
        "confidence": 0.91,
        "latitude": 38.6201,
        "longitude": 27.4398,
        "deleted": False,
        "eligible": True,
        "revision": 7,
    }
    values.update(overrides)
    return PostMeta(**values)


def _post(**overrides: Any) -> PostRow:
    values: dict[str, Any] = {
        "id": POST,
        "author_id": AUTHOR,
        "kind": PostKind.OBSERVATION,
        "observation_id": OBSERVATION,
        "body": None,
        "visibility": ContentVisibility.PUBLIC,
        "like_count": 4,
        "comment_count": 5,
        "bookmark_count": 6,
        "is_feed_eligible": True,
        "created_at": CREATED,
        "is_deleted": False,
    }
    values.update(overrides)
    return PostRow(**values)


def _facts(**overrides: Any) -> ProjectionFacts:
    values: dict[str, Any] = {
        "observation_id": OBSERVATION,
        "user_id": AUTHOR,
        "status": ObservationStatus.VERIFIED,
        "is_deleted": False,
        "visibility": ContentVisibility.PUBLIC,
        "location_visibility": LocationVisibility.GENERALIZED,
        "species_id": SPECIES,
        "category_code": "flower",
        "is_location_sensitive": True,
        "observed_at": CREATED,
        "verified_at": CREATED,
        "verification_method": VerificationMethod.AUTOMATIC,
        "confidence_score": 0.91,
        "media_id": MEDIA,
        "public_point": PublicPoint(38.6201, 27.4398),
        "cell": 0x86_1E_8D_2C_FF_FF_FF_FF,
        "cell_resolution": 6,
    }
    values.update(overrides)
    return ProjectionFacts(**values)


def _card(**overrides: Any) -> ObservationCard:
    values: dict[str, Any] = {
        "observation_id": OBSERVATION,
        "user_id": AUTHOR,
        "species_id": SPECIES,
        "category_code": "flower",
        "observed_at": CREATED,
        "verified_at": CREATED,
        "visibility": ContentVisibility.PUBLIC,
        "location": PublicLocation(LocationVisibility.HIDDEN, None, None, None, None, None),
        "media_id": MEDIA,
        "is_deleted": False,
        "status": ObservationStatus.VERIFIED,
    }
    values.update(overrides)
    return ObservationCard(**values)


def test_the_hash_round_trips() -> None:
    meta = _meta()
    fields = meta.fields()

    assert fields == {
        "author_id": str(AUTHOR),
        "kind": "observation",
        "observation_id": str(OBSERVATION),
        "created_ms": str(created_ms(CREATED)),
        "visibility": "public",
        "species_id": str(SPECIES),
        "rarity": "0.8",
        "confidence": "0.91",
        "lat": "38.6201",
        "lon": "27.4398",
        "deleted": "0",
        "eligible": "1",
        "rev": "7",
    }
    assert PostMeta.parse(POST, fields) == meta
    assert meta.location == PublicPoint(38.6201, 27.4398)
    assert meta.created_at == CREATED


def test_absent_values_are_left_out_of_the_hash() -> None:
    meta = _meta(
        kind=PostKind.NOTE,
        observation_id=None,
        species_id=None,
        rarity=None,
        confidence=None,
        latitude=None,
        longitude=None,
    )
    fields = meta.fields()

    assert not {"observation_id", "species_id", "rarity", "confidence", "lat", "lon"} & set(fields)
    assert PostMeta.parse(POST, fields) == meta
    assert meta.location is None


@pytest.mark.parametrize(
    ("field", "value"),
    [("author_id", "not-a-uuid"), ("kind", "video"), ("created_ms", "x"), ("rarity", "inf")],
)
def test_a_malformed_hash_is_rejected(field: str, value: str) -> None:
    fields = _meta().fields()
    fields[field] = value

    with pytest.raises((ValueError, KeyError)):
        PostMeta.parse(POST, fields)


def test_a_hash_missing_a_required_field_is_rejected() -> None:
    fields = _meta().fields()
    del fields["eligible"]

    with pytest.raises(KeyError):
        PostMeta.parse(POST, fields)


def test_a_hash_without_a_revision_has_revision_zero_and_phase_3_counters_are_ignored() -> None:
    fields = _meta().fields()
    del fields["rev"]
    fields.update(likes="1", comments="2", bookmarks="3")

    assert PostMeta.parse(POST, fields) == _meta(revision=0)


def test_the_ranking_candidate_takes_the_counters_it_is_given() -> None:
    candidate = _meta().candidate(likes=4, comments=5, bookmarks=6)

    assert (candidate.like_count, candidate.comment_count, candidate.bookmark_count) == (4, 5, 6)
    assert candidate.location == PublicPoint(38.6201, 27.4398)
    assert candidate.species_rarity == 0.8


@pytest.mark.parametrize(
    ("overrides", "live"),
    [
        ({}, True),
        ({"deleted": True}, False),
        ({"eligible": False}, False),
        ({"visibility": ContentVisibility.PRIVATE}, False),
        ({"visibility": ContentVisibility.FOLLOWERS}, True),
    ],
)
def test_only_live_eligible_non_private_metadata_is_rankable(
    overrides: dict[str, Any], live: bool
) -> None:
    assert _meta(**overrides).is_live is live


def test_milliseconds_round_trip() -> None:
    assert from_created_ms(created_ms(CREATED)) == CREATED
    assert created_ms(datetime(1970, 1, 1, 0, 0, 1, tzinfo=UTC)) == 1000


def test_tombstone_fields_hold_only_known_values() -> None:
    assert tombstone_fields(author_id=None, created=None, visibility=None) == {}
    assert set(tombstone_of(_post())) == TOMBSTONE_FIELDS
    assert tombstone_of(_post()) == {
        "author_id": str(AUTHOR),
        "created_ms": str(created_ms(CREATED)),
        "visibility": "public",
        "kind": "observation",
        "observation_id": str(OBSERVATION),
    }


def test_metadata_carries_the_public_point_rarity_and_confidence() -> None:
    rarity = RarityFacts(SPECIES, "flower", is_endemic=True, is_protected=False, rarity_score=0.3)

    meta = post_meta(_post(revision=7), _facts(), rarity)

    assert meta == _meta(rarity=1.0, confidence=0.91)


def test_metadata_stores_the_effective_visibility() -> None:
    narrowed = post_meta(_post(), _facts(visibility=ContentVisibility.FOLLOWERS), None)
    private = post_meta(_post(), _facts(visibility=ContentVisibility.PRIVATE), None)

    assert narrowed.visibility is ContentVisibility.FOLLOWERS
    assert private.visibility is ContentVisibility.PRIVATE
    assert not private.is_live


def test_metadata_of_a_hidden_location_has_no_coordinates() -> None:
    meta = post_meta(_post(), _facts(public_point=None, cell=None, cell_resolution=None), None)

    assert meta.latitude is None
    assert meta.longitude is None
    assert meta.rarity is None
    assert "lat" not in meta.fields()


@pytest.mark.parametrize(
    ("method", "score", "expected"),
    [
        (VerificationMethod.EXPERT, 0.4, 1.0),
        (VerificationMethod.AUTOMATIC, 0.87, 0.87),
        (VerificationMethod.COMMUNITY, 0.87, None),
        (None, None, None),
    ],
)
def test_verification_confidence(
    method: VerificationMethod | None, score: float | None, expected: float | None
) -> None:
    facts = _facts(verification_method=method, confidence_score=score)

    assert verification_confidence(facts) == expected


@pytest.mark.parametrize(
    ("post", "observation", "expected"),
    [
        (_post(), _facts(), True),
        (None, _facts(), False),
        (_post(is_deleted=True), _facts(), False),
        (_post(is_feed_eligible=False), _facts(), False),
        (_post(visibility=ContentVisibility.PRIVATE), _facts(), False),
        (_post(), None, False),
        (_post(), _facts(is_deleted=True), False),
        (_post(), _facts(status=ObservationStatus.REJECTED), False),
        (_post(), _facts(visibility=ContentVisibility.PRIVATE), False),
        (_post(), _card(), True),
        (_post(), _card(visibility=ContentVisibility.FOLLOWERS), True),
        (_post(kind=PostKind.NOTE, observation_id=None, body="hi"), None, True),
    ],
)
def test_publishability(
    post: PostRow | None, observation: ProjectionFacts | ObservationCard | None, expected: bool
) -> None:
    assert is_publishable(post, observation) is expected


@pytest.mark.parametrize(
    ("post", "observation", "state"),
    [
        (_post(), _facts(), PostState.PUBLISHABLE),
        (None, None, PostState.PERMANENT),
        (_post(is_deleted=True), _facts(), PostState.PERMANENT),
        (_post(), None, PostState.PERMANENT),
        (_post(), _facts(is_deleted=True), PostState.PERMANENT),
        (_post(), _facts(status=ObservationStatus.REJECTED), PostState.PERMANENT),
        (_post(), _facts(status=ObservationStatus.PENDING), PostState.PERMANENT),
        (_post(is_feed_eligible=False), _facts(), PostState.TRANSIENT),
        (_post(), _facts(visibility=ContentVisibility.PRIVATE), PostState.TRANSIENT),
        (_post(visibility=ContentVisibility.PRIVATE), _facts(), PostState.TRANSIENT),
        (_post(), _facts(visibility=ContentVisibility.FOLLOWERS), PostState.PUBLISHABLE),
        (
            _post(kind=PostKind.NOTE, observation_id=None, body="hi", is_feed_eligible=False),
            None,
            PostState.TRANSIENT,
        ),
        (_post(kind=PostKind.PHOTO, observation_id=None), None, PostState.PUBLISHABLE),
    ],
)
def test_post_states_tell_permanent_from_transient(
    post: PostRow | None, observation: ProjectionFacts | None, state: PostState
) -> None:
    assert post_state(post, observation) is state


def test_the_stricter_visibility_wins() -> None:
    assert effective_visibility(_post(), _card()) is ContentVisibility.PUBLIC
    assert (
        effective_visibility(_post(), _card(visibility=ContentVisibility.FOLLOWERS))
        is ContentVisibility.FOLLOWERS
    )
    assert (
        effective_visibility(_post(visibility=ContentVisibility.FOLLOWERS), _card())
        is ContentVisibility.FOLLOWERS
    )
    assert effective_visibility(_post(), None) is ContentVisibility.PUBLIC
    assert (
        effective_visibility(
            _post(visibility=ContentVisibility.FOLLOWERS),
            _card(visibility=ContentVisibility.PUBLIC),
        )
        is ContentVisibility.FOLLOWERS
    )
