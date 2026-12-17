"""Duplicate and near-duplicate image detection (shared by the verification
worker and the expert panel).

Three signals, computed by :mod:`app.modules.media.processing` and stored on
``media_assets`` / ``media_embeddings``:

* ``sha256`` of the original bytes: an exact copy of a file.
* 64-bit perceptual (pHash) and difference (dHash) hashes, stored as signed
  BIGINT: a re-encoded, recompressed or resized copy differs in only a few
  bits (:func:`hamming`).
* the image embedding (:mod:`app.modules.media.embedding`): cosine similarity
  near 1.0 for copies.

:func:`find_duplicates` gathers candidates from an exact ``sha256`` match,
the nearest embeddings (approximate search over the current model version's
partial HNSW index, ``embedding_version_clause()``) and an exact ``phash``
match (B-tree index), then confirms every non-exact candidate with both
Hamming distances. Candidates are never the media itself and never deleted
media; observations have exactly one photo (``observations.media_id`` is
unique), so excluding the media itself also excludes "the other media of the
same observation". Only purposes in ``purposes`` are searched (by default
observation photos and curated species reference images, which catches
copies of encyclopedia and internet images).

:func:`find_similar` ranks the most similar media for the expert panel,
without thresholds.

Everything here is a read; nothing commits.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

import imagehash
import sqlalchemy as sa
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import VerificationSettings
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import (
    EMBEDDING_DIM,
    MediaAsset,
    MediaEmbedding,
    embedding_version_clause,
)

HASH_BITS: Final = 64
_MASK_64: Final = (1 << HASH_BITS) - 1
_SIGN_BIT: Final = 1 << (HASH_BITS - 1)
# imagehash's hash_size giving 8 x 8 = 64 bits.
_HASH_SIZE: Final = 8
# pgvector's default number of HNSW candidates (hnsw.ef_search); an index scan
# returns at most this many rows, so larger limits raise it for the query.
_DEFAULT_HNSW_EF_SEARCH: Final = 40
# find_similar asks the index for this many times ``limit`` neighbours (at
# least _MIN_SIMILAR_CANDIDATES): deleted media and other purposes are only
# filtered out afterwards and must not take the few places of the result.
_SIMILAR_OVERFETCH: Final = 4
_MIN_SIMILAR_CANDIDATES: Final = 20

DEFAULT_DUPLICATE_PURPOSES: Final[tuple[MediaPurpose, ...]] = (
    MediaPurpose.OBSERVATION,
    MediaPurpose.SPECIES_REFERENCE,
)


def to_signed_64(value: int) -> int:
    """An unsigned 64-bit value as the signed integer PostgreSQL BIGINT stores."""
    value &= _MASK_64
    return value - (1 << HASH_BITS) if value & _SIGN_BIT else value


def hamming(a: int, b: int) -> int:
    """Number of differing bits of two 64-bit hashes (signed or unsigned)."""
    return ((a ^ b) & _MASK_64).bit_count()


def _hash_value(image_hash: imagehash.ImageHash) -> int:
    return to_signed_64(int(str(image_hash), 16))


@dataclass(frozen=True, slots=True)
class ImageHashes:
    """Content hashes of one image: hex SHA-256 of the bytes, signed 64-bit pHash and dHash."""

    sha256: str
    phash: int
    dhash: int


def compute_hashes(data: bytes, image: Image.Image) -> ImageHashes:
    """Hashes of an original: SHA-256 of ``data`` (the stored bytes) and the
    perceptual hashes of ``image`` (the decoded, EXIF-transposed picture).

    CPU bound: callers on an event loop run it in a worker thread.
    """
    return ImageHashes(
        sha256=hashlib.sha256(data).hexdigest(),
        phash=_hash_value(imagehash.phash(image, hash_size=_HASH_SIZE)),
        dhash=_hash_value(imagehash.dhash(image, hash_size=_HASH_SIZE)),
    )


@dataclass(frozen=True, slots=True)
class DuplicateThresholds:
    """When a candidate counts as a near duplicate.

    A candidate from the embedding search needs a cosine similarity of at
    least ``embedding_min_similarity``; every non-exact candidate needs a
    pHash distance of at most ``phash_max_distance`` and a dHash distance of
    at most ``dhash_max_distance``. ``candidate_limit`` bounds each candidate
    source.
    """

    phash_max_distance: int
    dhash_max_distance: int
    embedding_min_similarity: float
    candidate_limit: int

    def __post_init__(self) -> None:
        if not 0 <= self.phash_max_distance <= HASH_BITS:
            msg = f"phash_max_distance must be within 0..{HASH_BITS}"
            raise ValueError(msg)
        if not 0 <= self.dhash_max_distance <= HASH_BITS:
            msg = f"dhash_max_distance must be within 0..{HASH_BITS}"
            raise ValueError(msg)
        if not 0.0 <= self.embedding_min_similarity <= 1.0:
            msg = "embedding_min_similarity must be within 0..1"
            raise ValueError(msg)
        if self.candidate_limit < 1:
            msg = "candidate_limit must be >= 1"
            raise ValueError(msg)

    @classmethod
    def from_settings(cls, settings: VerificationSettings) -> DuplicateThresholds:
        return cls(
            phash_max_distance=settings.duplicate_phash_max_distance,
            dhash_max_distance=settings.duplicate_dhash_max_distance,
            embedding_min_similarity=settings.duplicate_embedding_min_similarity,
            candidate_limit=settings.duplicate_candidate_limit,
        )


class DuplicateKind(StrEnum):
    EXACT = "exact"  # identical bytes (sha256)
    NEAR = "near"  # confirmed by both perceptual hash distances


@dataclass(frozen=True, slots=True)
class DuplicateMatch:
    """Another media asset that duplicates the one being checked.

    ``similarity`` is the cosine similarity of the two embeddings of the
    current model version, ``None`` when either has none.
    """

    media_id: uuid.UUID
    kind: DuplicateKind
    phash_distance: int
    dhash_distance: int
    similarity: float | None
    purpose: MediaPurpose


@dataclass(frozen=True, slots=True)
class SimilarMedia:
    """A visually similar media asset (expert panel); distances are ``None``
    when either asset has no hash."""

    media_id: uuid.UUID
    purpose: MediaPurpose
    similarity: float | None
    phash_distance: int | None
    dhash_distance: int | None


@dataclass(frozen=True, slots=True)
class _Candidate:
    media_id: uuid.UUID
    purpose: MediaPurpose
    sha256: str | None
    phash: int | None
    dhash: int | None
    similarity: float | None


def _candidate_filter(
    media_id: uuid.UUID, purposes: Iterable[MediaPurpose]
) -> tuple[sa.ColumnElement[bool], ...]:
    return (
        MediaAsset.id != media_id,
        MediaAsset.deleted_at.is_(None),
        MediaAsset.status != MediaStatus.DELETED,
        MediaAsset.purpose.in_(list(purposes)),
    )


def _checked_embedding(embedding: Sequence[float]) -> list[float]:
    vector = [float(value) for value in embedding]
    if len(vector) != EMBEDDING_DIM:
        msg = f"embeddings have {EMBEDDING_DIM} dimensions, got {len(vector)}"
        raise ValueError(msg)
    return vector


def nearest_embeddings_statement(
    media_id: uuid.UUID, embedding: Sequence[float], *, limit: int
) -> sa.Select[tuple[uuid.UUID, float]]:
    """The approximate nearest-neighbour query (cosine distance, current model version).

    Exactly the shape the version's partial HNSW index serves: the version as
    a literal (``embedding_version_clause()``), ORDER BY distance, LIMIT.
    Asset filters (purpose, deletion) are applied to its result afterwards,
    so they cannot defeat the index.
    """
    distance = MediaEmbedding.embedding.cosine_distance(_checked_embedding(embedding))
    return (
        sa.select(MediaEmbedding.media_id, distance.label("distance"))
        .where(embedding_version_clause(), MediaEmbedding.media_id != media_id)
        .order_by(distance)
        .limit(limit)
    )


async def _nearest_embeddings(
    session: AsyncSession, media_id: uuid.UUID, embedding: list[float], *, limit: int
) -> dict[uuid.UUID, float]:
    """Nearest neighbours of ``embedding``: media id -> cosine similarity."""
    if limit > _DEFAULT_HNSW_EF_SEARCH:
        # Transaction-local: the index scan must consider at least ``limit`` rows.
        await session.execute(
            sa.select(sa.func.set_config("hnsw.ef_search", str(limit), sa.true()))
        )
    rows = await session.execute(nearest_embeddings_statement(media_id, embedding, limit=limit))
    return {row.media_id: 1.0 - float(row.distance) for row in rows}


async def _candidates(
    session: AsyncSession,
    ids: Iterable[uuid.UUID],
    *,
    media_id: uuid.UUID,
    purposes: Iterable[MediaPurpose],
    embedding: list[float] | None,
) -> list[_Candidate]:
    wanted = set(ids)
    if not wanted:
        return []
    similarity: sa.ColumnElement[Any] = (
        sa.null()
        if embedding is None
        else 1.0 - MediaEmbedding.embedding.cosine_distance(embedding)
    )
    rows = await session.execute(
        sa.select(
            MediaAsset.id,
            MediaAsset.purpose,
            MediaAsset.sha256,
            MediaAsset.phash,
            MediaAsset.dhash,
            similarity.label("similarity"),
        )
        .outerjoin(
            MediaEmbedding,
            sa.and_(MediaEmbedding.media_id == MediaAsset.id, embedding_version_clause()),
        )
        .where(MediaAsset.id.in_(wanted), *_candidate_filter(media_id, purposes))
    )
    return [
        _Candidate(
            media_id=row.id,
            purpose=row.purpose,
            sha256=row.sha256,
            phash=row.phash,
            dhash=row.dhash,
            similarity=None if row.similarity is None else float(row.similarity),
        )
        for row in rows
    ]


async def _ids_where(
    session: AsyncSession,
    condition: sa.ColumnElement[bool],
    *,
    media_id: uuid.UUID,
    purposes: Iterable[MediaPurpose],
    limit: int,
) -> list[uuid.UUID]:
    """Earliest ``limit`` candidate ids matching ``condition``."""
    rows = await session.scalars(
        sa.select(MediaAsset.id)
        .where(condition, *_candidate_filter(media_id, purposes))
        .order_by(MediaAsset.created_at, MediaAsset.id)
        .limit(limit)
    )
    return list(rows)


def _distance(a: int | None, b: int | None) -> int | None:
    return None if a is None or b is None else hamming(a, b)


async def find_duplicates(
    session: AsyncSession,
    media_id: uuid.UUID,
    *,
    hashes: ImageHashes,
    embedding: Sequence[float] | None,
    thresholds: DuplicateThresholds,
    purposes: Iterable[MediaPurpose] = DEFAULT_DUPLICATE_PURPOSES,
) -> list[DuplicateMatch]:
    """Media assets duplicating ``media_id`` (whose hashes and embedding are given).

    Exact matches (same ``sha256``) come first, oldest first; near matches
    follow ordered by pHash distance, dHash distance, then descending
    similarity. Each media appears once. See the module docstring for the
    candidate sources and exclusions.
    """
    purposes = tuple(purposes)
    limit = thresholds.candidate_limit
    vector = None if embedding is None else _checked_embedding(embedding)

    exact_ids = await _ids_where(
        session,
        MediaAsset.sha256 == hashes.sha256,
        media_id=media_id,
        purposes=purposes,
        limit=limit,
    )
    phash_ids = await _ids_where(
        session,
        MediaAsset.phash == hashes.phash,
        media_id=media_id,
        purposes=purposes,
        limit=limit,
    )
    nearest: dict[uuid.UUID, float] = {}
    if vector is not None:
        nearest = await _nearest_embeddings(session, media_id, vector, limit=limit)
    embedding_ids = [
        candidate_id
        for candidate_id, similarity in nearest.items()
        if similarity >= thresholds.embedding_min_similarity
    ]

    candidates = await _candidates(
        session,
        [*exact_ids, *phash_ids, *embedding_ids],
        media_id=media_id,
        purposes=purposes,
        embedding=vector,
    )
    exact_order = {candidate_id: index for index, candidate_id in enumerate(exact_ids)}
    exact: list[tuple[int, DuplicateMatch]] = []
    near: list[DuplicateMatch] = []
    for candidate in candidates:
        phash_distance = _distance(candidate.phash, hashes.phash)
        dhash_distance = _distance(candidate.dhash, hashes.dhash)
        if candidate.sha256 == hashes.sha256:
            match = DuplicateMatch(
                media_id=candidate.media_id,
                kind=DuplicateKind.EXACT,
                phash_distance=phash_distance or 0,
                dhash_distance=dhash_distance or 0,
                similarity=candidate.similarity,
                purpose=candidate.purpose,
            )
            exact.append((exact_order.get(candidate.media_id, len(exact_order)), match))
            continue
        if (
            phash_distance is not None
            and dhash_distance is not None
            and phash_distance <= thresholds.phash_max_distance
            and dhash_distance <= thresholds.dhash_max_distance
        ):
            near.append(
                DuplicateMatch(
                    media_id=candidate.media_id,
                    kind=DuplicateKind.NEAR,
                    phash_distance=phash_distance,
                    dhash_distance=dhash_distance,
                    similarity=candidate.similarity,
                    purpose=candidate.purpose,
                )
            )
    exact.sort(key=lambda item: item[0])
    near.sort(
        key=lambda match: (
            match.phash_distance,
            match.dhash_distance,
            -(match.similarity if match.similarity is not None else -1.0),
            match.media_id,
        )
    )
    return [match for _, match in exact] + near


async def find_similar(
    session: AsyncSession,
    media_id: uuid.UUID,
    *,
    limit: int,
    purposes: Iterable[MediaPurpose] = DEFAULT_DUPLICATE_PURPOSES,
) -> list[SimilarMedia]:
    """The ``limit`` media most similar to ``media_id`` (expert panel).

    Candidates are the nearest embeddings of the current model version plus
    exact pHash matches; ranked by descending similarity (assets without an
    embedding last), then pHash and dHash distance. Empty when the media is
    unknown or has neither an embedding nor hashes.
    """
    if limit < 1:
        msg = "limit must be >= 1"
        raise ValueError(msg)
    purposes = tuple(purposes)
    source = (
        await session.execute(
            sa.select(MediaAsset.phash, MediaAsset.dhash, MediaEmbedding.embedding)
            .outerjoin(
                MediaEmbedding,
                sa.and_(MediaEmbedding.media_id == MediaAsset.id, embedding_version_clause()),
            )
            .where(MediaAsset.id == media_id)
        )
    ).one_or_none()
    if source is None:
        return []
    vector = None if source.embedding is None else _checked_embedding(source.embedding)
    ids: list[uuid.UUID] = []
    if vector is not None:
        candidates_wanted = max(limit * _SIMILAR_OVERFETCH, _MIN_SIMILAR_CANDIDATES)
        ids.extend(await _nearest_embeddings(session, media_id, vector, limit=candidates_wanted))
    if source.phash is not None:
        ids.extend(
            await _ids_where(
                session,
                MediaAsset.phash == source.phash,
                media_id=media_id,
                purposes=purposes,
                limit=limit,
            )
        )
    candidates = await _candidates(
        session, ids, media_id=media_id, purposes=purposes, embedding=vector
    )
    similar = [
        SimilarMedia(
            media_id=candidate.media_id,
            purpose=candidate.purpose,
            similarity=candidate.similarity,
            phash_distance=_distance(candidate.phash, source.phash),
            dhash_distance=_distance(candidate.dhash, source.dhash),
        )
        for candidate in candidates
    ]
    similar.sort(
        key=lambda item: (
            item.similarity is None,
            -(item.similarity or 0.0),
            item.phash_distance if item.phash_distance is not None else HASH_BITS + 1,
            item.dhash_distance if item.dhash_distance is not None else HASH_BITS + 1,
            item.media_id,
        )
    )
    return similar[:limit]
