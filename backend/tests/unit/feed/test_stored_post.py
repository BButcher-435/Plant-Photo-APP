"""The memoized conversion of a stored ``feed:post`` hash (regression of the
Phase 3 latency fix): a pure function of the post id and the hash's values."""

from __future__ import annotations

import uuid

import pytest

from app.core.enums import ContentVisibility
from app.modules.feed.timeline import PostMeta, PostTombstone, parse_uuid, stored_post
from app.modules.social.enums import PostKind

POST = uuid.UUID("0190a000-0000-7000-8000-0000000000b1")
AUTHOR = uuid.UUID("0190a000-0000-7000-8000-0000000000b2")
OBSERVATION = uuid.UUID("0190a000-0000-7000-8000-0000000000b3")


def _values(**overrides: bytes | None) -> tuple[bytes | None, ...]:
    """Values in the store's field order (author_id, kind, observation_id, created_ms,
    visibility, species_id, rarity, confidence, lat, lon, deleted, eligible, rev)."""
    fields: dict[str, bytes | None] = {
        "author_id": str(AUTHOR).encode(),
        "kind": b"observation",
        "observation_id": str(OBSERVATION).encode(),
        "created_ms": b"1778400000000",
        "visibility": b"public",
        "species_id": None,
        "rarity": None,
        "confidence": b"0.9",
        "lat": b"40.11",
        "lon": b"29.07",
        "deleted": b"0",
        "eligible": b"1",
        "rev": b"3",
    }
    fields.update(overrides)
    return tuple(fields.values())


def test_live_values_become_the_metadata_and_repeat_reads_share_it() -> None:
    meta = stored_post(POST, _values())

    assert meta == PostMeta(
        post_id=POST,
        author_id=AUTHOR,
        kind=PostKind.OBSERVATION,
        observation_id=OBSERVATION,
        created_ms=1_778_400_000_000,
        visibility=ContentVisibility.PUBLIC,
        species_id=None,
        rarity=None,
        confidence=0.9,
        latitude=40.11,
        longitude=29.07,
        deleted=False,
        eligible=True,
        revision=3,
    )
    # Memoized: the same values give the very same (immutable) object.
    assert stored_post(POST, _values()) is meta
    # Other values are another entry, never the cached one.
    assert stored_post(POST, _values(rev=b"4")) != meta


def test_a_hash_written_before_revisions_has_revision_zero() -> None:
    meta = stored_post(POST, _values(rev=None))

    assert isinstance(meta, PostMeta)
    assert meta.revision == 0


@pytest.mark.parametrize(
    "values",
    [
        pytest.param(_values(author_id=b"not-a-uuid"), id="malformed id"),
        pytest.param(_values(kind=None), id="missing required field"),
        pytest.param(_values(lat=b"nan"), id="non-finite coordinate"),
        pytest.param((None,) * 13, id="missing hash"),
    ],
)
def test_missing_or_malformed_hashes_are_absent(values: tuple[bytes | None, ...]) -> None:
    assert stored_post(POST, values) is None


def test_a_tombstone_keeps_only_its_author() -> None:
    assert stored_post(POST, _values(deleted=b"1")) == PostTombstone(post_id=POST, author_id=AUTHOR)
    bare = (None,) * 10 + (b"1", None, None)
    assert stored_post(POST, bare) == PostTombstone(post_id=POST, author_id=None)


def test_parse_uuid_is_cached_and_rejects_malformed_text() -> None:
    text = str(AUTHOR)
    assert parse_uuid(text) == AUTHOR
    assert parse_uuid(text) is parse_uuid(text)
    with pytest.raises(ValueError, match="badly formed"):
        parse_uuid("feed")
