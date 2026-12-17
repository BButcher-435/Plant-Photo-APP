"""Hash arithmetic, hash computation and thresholds of the duplicate search."""

from __future__ import annotations

import hashlib
import uuid

import pytest
from sqlalchemy.dialects import postgresql

from app.core.config import VerificationSettings
from app.modules.media.dedup import (
    HASH_BITS,
    DuplicateThresholds,
    compute_hashes,
    hamming,
    nearest_embeddings_statement,
    to_signed_64,
)
from app.modules.media.models import EMBEDDING_DIM
from tests.factories.media import image_bytes, synthetic_picture

_INT64_MIN = -(1 << 63)
_INT64_MAX = (1 << 63) - 1


@pytest.mark.parametrize(
    ("unsigned", "signed"),
    [(0, 0), (1, 1), ((1 << 63) - 1, _INT64_MAX), (1 << 63, _INT64_MIN), ((1 << 64) - 1, -1)],
)
def test_to_signed_64_matches_postgres_bigint(unsigned: int, signed: int) -> None:
    assert to_signed_64(unsigned) == signed
    assert to_signed_64(signed) == signed


def test_hamming_counts_differing_bits_of_signed_and_unsigned_values() -> None:
    assert hamming(0, 0) == 0
    assert hamming(0, -1) == HASH_BITS
    assert hamming(0b1011, 0b0001) == 2
    assert hamming(to_signed_64(1 << 63), 0) == 1
    assert hamming(-1, (1 << 64) - 1) == 0


def test_compute_hashes_is_deterministic_and_bigint_safe() -> None:
    data = image_bytes(7)
    picture = synthetic_picture(7)

    first = compute_hashes(data, picture)
    second = compute_hashes(data, synthetic_picture(7))

    assert first == second
    assert first.sha256 == hashlib.sha256(data).hexdigest()
    for value in (first.phash, first.dhash):
        assert _INT64_MIN <= value <= _INT64_MAX


def test_different_pictures_have_distant_hashes() -> None:
    first = compute_hashes(b"a", synthetic_picture(1))
    second = compute_hashes(b"b", synthetic_picture(2))

    assert hamming(first.phash, second.phash) > 6
    assert hamming(first.dhash, second.dhash) > 8


def test_thresholds_from_settings() -> None:
    settings = VerificationSettings(
        duplicate_phash_max_distance=5,
        duplicate_dhash_max_distance=7,
        duplicate_embedding_min_similarity=0.95,
        duplicate_candidate_limit=12,
    )

    assert DuplicateThresholds.from_settings(settings) == DuplicateThresholds(
        phash_max_distance=5,
        dhash_max_distance=7,
        embedding_min_similarity=0.95,
        candidate_limit=12,
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"phash_max_distance": -1},
        {"dhash_max_distance": 65},
        {"embedding_min_similarity": 1.5},
        {"candidate_limit": 0},
    ],
)
def test_thresholds_reject_impossible_values(overrides: dict[str, float]) -> None:
    values: dict[str, float] = {
        "phash_max_distance": 6,
        "dhash_max_distance": 8,
        "embedding_min_similarity": 0.97,
        "candidate_limit": 20,
    }
    values.update(overrides)
    with pytest.raises(ValueError, match="must be"):
        DuplicateThresholds(**values)  # type: ignore[arg-type]


def test_nearest_statement_inlines_the_model_version_for_the_partial_index() -> None:
    statement = nearest_embeddings_statement(uuid.uuid4(), [0.0] * EMBEDDING_DIM, limit=5)

    sql = str(
        statement.compile(
            dialect=postgresql.asyncpg.dialect(), compile_kwargs={"render_postcompile": True}
        )
    )
    # The planner only uses a partial index when its predicate is provably
    # implied: a literal, never a bind parameter.
    assert "media_embeddings.model_version = 'v1'" in sql
    assert "ORDER BY media_embeddings.embedding <=> $1" in sql
    assert "LIMIT" in sql


def test_nearest_statement_rejects_vectors_of_the_wrong_dimension() -> None:
    with pytest.raises(ValueError, match="dimensions"):
        nearest_embeddings_statement(uuid.uuid4(), [0.0, 1.0], limit=5)
