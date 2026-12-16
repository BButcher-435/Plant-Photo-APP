"""Duplicate search against PostgreSQL/pgvector: exact, near (ANN + hashes) and similar."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence

import pytest
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import MediaSettings, VerificationSettings
from app.modules.media.dedup import (
    DuplicateKind,
    DuplicateThresholds,
    ImageHashes,
    find_duplicates,
    find_similar,
    nearest_embeddings_statement,
    to_signed_64,
)
from app.modules.media.embedding import GrayscaleThumbnailEmbedder
from app.modules.media.enums import MediaPurpose
from app.modules.media.models import EMBEDDING_DIM
from app.modules.media.processing import ImageAnalysis, analyse_image
from tests.factories.media import (
    CONTENT_TYPE_BY_FORMAT,
    ImageFormat,
    image_bytes,
    insert_media_asset,
    reencoded,
)

_THRESHOLDS = DuplicateThresholds.from_settings(VerificationSettings())


def _analyse(data: bytes, fmt: ImageFormat = "JPEG") -> ImageAnalysis:
    return analyse_image(
        data,
        CONTENT_TYPE_BY_FORMAT[fmt],
        media=MediaSettings(),
        embedder=GrayscaleThumbnailEmbedder(),
    )


async def _insert(
    session: AsyncSession,
    analysis: ImageAnalysis,
    *,
    purpose: MediaPurpose = MediaPurpose.OBSERVATION,
    deleted: bool = False,
    embedding: bool = True,
    hashes: ImageHashes | None = None,
) -> uuid.UUID:
    hashes = hashes or analysis.hashes
    return await insert_media_asset(
        session,
        purpose=purpose,
        sha256=hashes.sha256,
        phash=hashes.phash,
        dhash=hashes.dhash,
        embedding=analysis.embedding if embedding else None,
        deleted=deleted,
    )


async def _find(
    session: AsyncSession,
    media_id: uuid.UUID,
    analysis: ImageAnalysis,
    *,
    embedding: Sequence[float] | None = None,
    thresholds: DuplicateThresholds = _THRESHOLDS,
    use_embedding: bool = True,
) -> list[uuid.UUID]:
    matches = await find_duplicates(
        session,
        media_id,
        hashes=analysis.hashes,
        embedding=(embedding or analysis.embedding) if use_embedding else None,
        thresholds=thresholds,
    )
    await session.commit()
    return [match.media_id for match in matches]


async def test_exact_copy_is_found(session: AsyncSession) -> None:
    analysis = _analyse(image_bytes(61))
    earlier = await _insert(session, analysis)
    current = await _insert(session, analysis)

    matches = await find_duplicates(
        session,
        current,
        hashes=analysis.hashes,
        embedding=analysis.embedding,
        thresholds=_THRESHOLDS,
    )

    assert len(matches) == 1
    match = matches[0]
    assert match.media_id == earlier
    assert match.kind is DuplicateKind.EXACT
    assert (match.phash_distance, match.dhash_distance) == (0, 0)
    assert match.similarity == pytest.approx(1.0)
    assert match.purpose is MediaPurpose.OBSERVATION


async def test_reencoded_copy_is_a_near_duplicate(session: AsyncSession) -> None:
    original = _analyse(image_bytes(62))
    copy = _analyse(reencoded(62, "WEBP"), "WEBP")
    earlier = await _insert(session, original)
    current = await _insert(session, copy)

    matches = await find_duplicates(
        session, current, hashes=copy.hashes, embedding=copy.embedding, thresholds=_THRESHOLDS
    )

    assert [match.media_id for match in matches] == [earlier]
    match = matches[0]
    assert match.kind is DuplicateKind.NEAR
    assert match.phash_distance <= _THRESHOLDS.phash_max_distance
    assert match.dhash_distance <= _THRESHOLDS.dhash_max_distance
    assert match.similarity is not None
    assert match.similarity >= _THRESHOLDS.embedding_min_similarity


async def test_unrelated_photos_are_not_duplicates(session: AsyncSession) -> None:
    for seed in range(70, 80):
        await _insert(session, _analyse(image_bytes(seed)))
    analysis = _analyse(image_bytes(81))
    current = await _insert(session, analysis)

    assert await _find(session, current, analysis) == []


async def test_the_media_itself_deleted_media_and_other_purposes_are_excluded(
    session: AsyncSession,
) -> None:
    analysis = _analyse(image_bytes(63))
    current = await _insert(session, analysis)
    await _insert(session, analysis, deleted=True)
    await _insert(session, analysis, purpose=MediaPurpose.POST)
    await _insert(session, analysis, purpose=MediaPurpose.AVATAR)

    assert await _find(session, current, analysis) == []


async def test_species_reference_images_are_searched(session: AsyncSession) -> None:
    reference = _analyse(image_bytes(64))
    curated = await _insert(session, reference, purpose=MediaPurpose.SPECIES_REFERENCE)
    copy = _analyse(reencoded(64, "PNG"), "PNG")
    current = await _insert(session, copy)

    matches = await find_duplicates(
        session, current, hashes=copy.hashes, embedding=copy.embedding, thresholds=_THRESHOLDS
    )

    assert [(match.media_id, match.purpose) for match in matches] == [
        (curated, MediaPurpose.SPECIES_REFERENCE)
    ]


async def test_purposes_can_be_narrowed(session: AsyncSession) -> None:
    analysis = _analyse(image_bytes(65))
    await _insert(session, analysis, purpose=MediaPurpose.SPECIES_REFERENCE)
    current = await _insert(session, analysis)

    matches = await find_duplicates(
        session,
        current,
        hashes=analysis.hashes,
        embedding=analysis.embedding,
        thresholds=_THRESHOLDS,
        purposes=(MediaPurpose.OBSERVATION,),
    )

    assert matches == []


async def test_equal_phash_finds_candidates_without_embeddings(session: AsyncSession) -> None:
    original = _analyse(image_bytes(66))
    earlier = await _insert(session, original, embedding=False)
    copy = _analyse(reencoded(66, "JPEG"), "JPEG")
    current = await _insert(session, copy, embedding=False)
    assert copy.hashes.phash == original.hashes.phash

    matches = await find_duplicates(
        session, current, hashes=copy.hashes, embedding=None, thresholds=_THRESHOLDS
    )

    assert [match.media_id for match in matches] == [earlier]
    assert matches[0].kind is DuplicateKind.NEAR
    assert matches[0].similarity is None


async def test_embedding_candidates_must_be_confirmed_by_both_hashes(
    session: AsyncSession,
) -> None:
    analysis = _analyse(image_bytes(67))
    # Same embedding, but perceptual hashes 10 bits apart: not a duplicate.
    flipped = ImageHashes(
        sha256="f" * 64,
        phash=to_signed_64(analysis.hashes.phash ^ 0x3FF),
        dhash=analysis.hashes.dhash,
    )
    await _insert(session, analysis, hashes=flipped)
    current = await _insert(session, analysis, hashes=ImageHashes("e" * 64, 0, 0))
    probe = ImageHashes("e" * 64, analysis.hashes.phash, analysis.hashes.dhash)

    matches = await find_duplicates(
        session, current, hashes=probe, embedding=analysis.embedding, thresholds=_THRESHOLDS
    )
    assert matches == []

    lenient = DuplicateThresholds(
        phash_max_distance=10,
        dhash_max_distance=8,
        embedding_min_similarity=0.97,
        candidate_limit=20,
    )
    lenient_matches = await find_duplicates(
        session, current, hashes=probe, embedding=analysis.embedding, thresholds=lenient
    )
    assert [match.phash_distance for match in lenient_matches] == [10]


async def test_embedding_candidates_below_the_similarity_threshold_are_ignored(
    session: AsyncSession,
) -> None:
    analysis = _analyse(image_bytes(68))
    other = _analyse(image_bytes(69))
    # Identical perceptual hashes but an unrelated embedding and pHash search
    # disabled by giving the probe a different pHash: only the ANN source could
    # find it, and its similarity is too low.
    await _insert(
        session,
        other,
        hashes=ImageHashes("d" * 64, analysis.hashes.phash ^ 1, analysis.hashes.dhash),
    )
    current = await _insert(session, analysis)

    assert await _find(session, current, analysis) == []


async def test_exact_matches_come_first_and_oldest_first(session: AsyncSession) -> None:
    analysis = _analyse(image_bytes(71))
    near_copy = await _insert(session, _analyse(reencoded(71, "WEBP"), "WEBP"))
    first = await _insert(session, analysis)
    second = await _insert(session, analysis)
    current = await _insert(session, analysis)

    matches = await find_duplicates(
        session,
        current,
        hashes=analysis.hashes,
        embedding=analysis.embedding,
        thresholds=_THRESHOLDS,
    )

    assert [match.media_id for match in matches] == [first, second, near_copy]
    assert [match.kind for match in matches] == [
        DuplicateKind.EXACT,
        DuplicateKind.EXACT,
        DuplicateKind.NEAR,
    ]


def _with_literals(statement: sa.Select[tuple[uuid.UUID, float]]) -> str:
    """The statement as asyncpg receives it, with its parameters inlined for EXPLAIN."""
    compiled = statement.compile(
        dialect=postgresql.asyncpg.dialect(), compile_kwargs={"render_postcompile": True}
    )
    params = compiled.construct_params()
    values = [params[name] for name in compiled.positiontup or ()]

    def literal(match: re.Match[str]) -> str:
        value = values[int(match.group(1)) - 1]
        if isinstance(value, list):
            return "'[" + ",".join(repr(float(item)) for item in value) + "]'::vector"
        if isinstance(value, uuid.UUID):
            return f"'{value}'"
        return str(int(value))

    return re.sub(r"\$(\d+)", literal, str(compiled))


async def test_the_ann_query_uses_the_partial_hnsw_index(session: AsyncSession) -> None:
    for seed in range(100, 140):
        await _insert(session, _analyse(image_bytes(seed)))
    probe = _analyse(image_bytes(141))
    sql = _with_literals(nearest_embeddings_statement(uuid.uuid4(), probe.embedding, limit=20))

    async with session.begin():
        # A tiny table is cheaper to scan and sort; forbid both to see that the
        # partial index is usable for this query at all (a bind parameter for
        # the version would make it unusable whatever the costs).
        await session.execute(sa.text("SET LOCAL enable_seqscan = off"))
        await session.execute(sa.text("SET LOCAL enable_sort = off"))
        plan = [row[0] for row in await session.execute(sa.text(f"EXPLAIN {sql}"))]

    assert any("ix_media_embeddings_v1_hnsw" in line for line in plan), plan


async def test_large_candidate_limits_raise_the_hnsw_search_width(session: AsyncSession) -> None:
    analysis = _analyse(image_bytes(150))
    copies = [await _insert(session, analysis) for _ in range(60)]
    current = copies.pop()

    thresholds = DuplicateThresholds(
        phash_max_distance=6,
        dhash_max_distance=8,
        embedding_min_similarity=0.97,
        candidate_limit=59,
    )
    matches = await find_duplicates(
        session,
        current,
        hashes=ImageHashes("0" * 64, analysis.hashes.phash ^ 1, analysis.hashes.dhash),
        embedding=analysis.embedding,
        thresholds=thresholds,
    )

    assert {match.media_id for match in matches} == set(copies)


async def test_find_similar_ranks_by_similarity(session: AsyncSession) -> None:
    original = _analyse(image_bytes(160))
    current = await _insert(session, original)
    close = await _insert(session, _analyse(reencoded(160, "WEBP"), "WEBP"))
    for seed in range(161, 166):
        await _insert(session, _analyse(image_bytes(seed)))
    await _insert(session, original, deleted=True)

    similar = await find_similar(session, current, limit=3)

    assert len(similar) == 3
    assert similar[0].media_id == close
    assert similar[0].phash_distance is not None
    assert similar[0].phash_distance <= _THRESHOLDS.phash_max_distance
    similarities = [item.similarity for item in similar]
    assert all(value is not None for value in similarities)
    assert similarities == sorted(similarities, reverse=True)  # type: ignore[type-var]
    assert current not in {item.media_id for item in similar}


async def test_find_similar_of_unknown_or_unhashed_media(session: AsyncSession) -> None:
    assert await find_similar(session, uuid.uuid4(), limit=3) == []
    bare = await insert_media_asset(session)
    assert await find_similar(session, bare, limit=3) == []
    with pytest.raises(ValueError, match="limit"):
        await find_similar(session, bare, limit=0)


async def test_embeddings_of_the_wrong_dimension_are_refused(session: AsyncSession) -> None:
    analysis = _analyse(image_bytes(170))
    current = await _insert(session, analysis)

    with pytest.raises(ValueError, match=str(EMBEDDING_DIM)):
        await find_duplicates(
            session, current, hashes=analysis.hashes, embedding=[0.5] * 3, thresholds=_THRESHOLDS
        )
