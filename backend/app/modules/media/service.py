"""Media module public interface: uploads, confirmation, briefs, URLs and visibility.

Other modules use only the functions and types of this module (and
:mod:`app.modules.media.processing` / :mod:`app.modules.media.dedup` for the
verification pipeline and the expert panel); they never read
``media_assets`` themselves.

Upload lifecycle
----------------
1. :func:`create_upload` (``POST /media/uploads``) registers a
   ``pending_upload`` asset whose ``object_key`` is a client-writable
   ``uploads/`` key and signs a presigned POST form for exactly that key,
   content type and declared size.
2. The client POSTs the file to the form.
3. :func:`confirm_upload` (called by the feature that uses the media, e.g.
   observation create) promotes the upload to its server-only ``ingested/``
   copy (``ObjectStorage.promote_upload``) and marks the asset ``uploaded``.
4. :func:`app.modules.media.processing.process_media` extracts hashes, EXIF
   and the embedding and writes the EXIF-free derivatives (``processed``).

Derivatives and visibility
--------------------------
``media_assets.variants`` maps each derivative to ``{"bucket": "public" |
"originals", "key": "derived/..."}`` (:class:`VariantLocation`). The bucket
follows ``app.core.storage.derivative_bucket(purpose, visibility)``; when the
visibility of the content changes, :func:`set_visibility` moves the objects
(same key in both buckets). :func:`variant_url` serves either bucket: a
public URL (CDN) or a short-lived presigned GET.

Every writer of derivatives holds the asset's visibility lock (a PostgreSQL
advisory lock) while it writes or deletes objects and updates ``variants``:
:func:`set_visibility` for its whole move, processing
(:func:`app.modules.media.processing.process_media`) through
:func:`lock_visibility_until_transaction_end` until its caller commits. So
``variants`` never points at objects another writer has moved or deleted.

Attachment and garbage collection
---------------------------------
Post, message and avatar media (:data:`ATTACHABLE_PURPOSES`) are attached by
the transaction that inserts their reference (:func:`mark_attached`). A
failing request discards only media proven unattached
(:func:`discard_unattached_media`); owner flows discard attached media with
:func:`discard_media`. Discarding is a status change in the caller's
transaction; the objects are deleted later by the media GC
(``circuif.maintenance.media_gc``), which runs :func:`discard_orphaned_media`
(never attached within ``media.orphan_grace_seconds``),
:func:`purge_attached_originals` (the EXIF-bearing originals of attached
media; only EXIF-free derivatives remain) and :func:`purge_discarded_media`.
The rows stay as tombstones without content-derived data (foreign keys stay
valid).

EXIF (which may hold GPS coordinates) is never part of a :class:`MediaBrief`
or any other value returned here.
"""

from __future__ import annotations

import uuid
import zlib
from collections.abc import AsyncIterator, Collection, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, Final

import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import InstrumentedAttribute

from app.core.config import MediaSettings
from app.core.enums import ContentVisibility
from app.core.errors import ConflictError, NotFoundError, RateLimitedError, ValidationError
from app.core.orm import uuid7, uuid_array_param, uuid_in
from app.core.redis import SlidingWindowRateLimiter, redis_manager
from app.core.storage import (
    Bucket,
    InvalidUploadError,
    KeySpace,
    ObjectInfo,
    ObjectNotFoundError,
    PresignedUpload,
    UnsupportedContentTypeError,
    UploadChangedError,
    UploadNotFoundError,
    build_derivative_key,
    build_upload_key,
    derivative_bucket,
    ingested_key,
    normalize_content_type,
    object_storage,
)
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset, MediaEmbedding

logger = structlog.get_logger(__name__)

# Purposes a client may request an upload for; the others (species reference
# images, badge icons, contest covers, event galleries) are system assets.
CLIENT_UPLOAD_PURPOSES: Final = frozenset(
    {MediaPurpose.OBSERVATION, MediaPurpose.POST, MediaPurpose.MESSAGE, MediaPurpose.AVATAR}
)
UPLOAD_LIMITER: Final = "media-upload"
# Media referenced by exactly one post, message or avatar: attached by the
# referencing transaction, discarded by the GC when never attached.
ATTACHABLE_PURPOSES: Final = frozenset(
    {MediaPurpose.POST, MediaPurpose.MESSAGE, MediaPurpose.AVATAR}
)

# Derivatives: every one is an EXIF-free WebP, named after its default size.
THUMBNAIL_VARIANT: Final = "thumb_256"
DISPLAY_VARIANT: Final = "display_1280"
VARIANT_NAMES: Final = (THUMBNAIL_VARIANT, DISPLAY_VARIANT)
DERIVATIVE_CONTENT_TYPE: Final = "image/webp"
# Public derivatives are cached by browsers and the CDN for an hour (a move
# back to private is therefore visible in caches for at most that long).
# Private derivatives are only ever served through short-lived presigned
# URLs: shared caches must not keep them.
PUBLIC_CACHE_CONTROL: Final = "public, max-age=3600"
PRIVATE_CACHE_CONTROL: Final = "private, no-store"

# Statuses of an asset whose original has been promoted to ``ingested/``.
CONFIRMED_STATUSES: Final = frozenset({MediaStatus.UPLOADED, MediaStatus.PROCESSED})

# Advisory lock class ("MEDI") serialising derivative writes of one asset;
# the object id is a 32-bit hash of the media id.
_VISIBILITY_LOCK_CLASS: Final = 0x4D454449
_INT4_OFFSET: Final = 1 << 31


# --- Errors ---------------------------------------------------------------------


class MediaNotFoundError(NotFoundError):
    """Unknown asset, or one the caller may not use (other owner or purpose, deleted)."""

    default_code = "media_not_found"
    default_detail = "The media asset was not found."


class MediaNotReadyError(ConflictError):
    """The asset is not in a state the operation needs (e.g. not uploaded yet)."""

    default_code = "media_not_ready"
    default_detail = "The media asset is not ready for this operation."


class MediaChangedError(ConflictError):
    """The asset's derivatives changed while their visibility was being changed."""

    default_code = "media_changed"
    default_detail = "The media asset changed concurrently; retry the operation."


class UnsupportedUploadTypeError(ValidationError):
    default_code = "unsupported_content_type"
    default_detail = "Only JPEG, PNG, WebP and HEIC images can be uploaded."


class UploadTooLargeError(ValidationError):
    default_code = "upload_too_large"
    default_detail = "The file is larger than the upload limit."

    def __init__(self, max_bytes: int) -> None:
        super().__init__(extensions={"max_bytes": max_bytes})


class UploadPurposeNotAllowedError(ValidationError):
    default_code = "purpose_not_allowed"
    default_detail = "Uploads for this purpose cannot be requested."


class UploadMissingError(ValidationError):
    default_code = "upload_missing"
    default_detail = "The file has not been uploaded to the upload form."


class UploadInvalidError(ValidationError):
    default_code = "upload_invalid"
    default_detail = "The uploaded file does not match the requested type or size."


class UploadChangedConflictError(ConflictError):
    default_code = "upload_changed"
    default_detail = "The uploaded file changed while it was being confirmed; confirm again."


# --- Values ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VariantLocation:
    """Where one derivative is stored (``media_assets.variants`` entry)."""

    bucket: Bucket
    key: str

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> VariantLocation:
        return cls(bucket=Bucket(value["bucket"]), key=str(value["key"]))

    def to_json(self) -> dict[str, str]:
        return {"bucket": self.bucket.value, "key": self.key}


@dataclass(frozen=True, slots=True)
class MediaBrief:
    """What other modules may know about a media asset (never EXIF)."""

    id: uuid.UUID
    owner_id: uuid.UUID | None
    purpose: MediaPurpose
    status: MediaStatus
    content_type: str
    width: int | None
    height: int | None
    variants: Mapping[str, VariantLocation]
    sha256: str | None
    phash: int | None
    dhash: int | None

    @property
    def variant_buckets(self) -> frozenset[Bucket]:
        """The buckets holding this asset's derivatives (empty before processing)."""
        return frozenset(location.bucket for location in self.variants.values())


@dataclass(frozen=True, slots=True)
class UploadTicket:
    """A registered upload: the asset id and the presigned form to POST the file to."""

    media_id: uuid.UUID
    upload: PresignedUpload
    max_bytes: int


def parse_variants(raw: Mapping[str, Any] | None) -> Mapping[str, VariantLocation]:
    """``media_assets.variants`` JSON as an immutable name -> location mapping."""
    return MappingProxyType(
        {name: VariantLocation.from_json(value) for name, value in (raw or {}).items()}
    )


def _brief(asset: MediaAsset) -> MediaBrief:
    return MediaBrief(
        id=asset.id,
        owner_id=asset.owner_id,
        purpose=asset.purpose,
        status=asset.status,
        content_type=asset.content_type,
        width=asset.width,
        height=asset.height,
        variants=parse_variants(asset.variants),
        sha256=asset.sha256,
        phash=asset.phash,
        dhash=asset.dhash,
    )


def cache_control_for(bucket: Bucket) -> str:
    """``Cache-Control`` of a derivative stored in ``bucket``."""
    return PUBLIC_CACHE_CONTROL if bucket is Bucket.PUBLIC else PRIVATE_CACHE_CONTROL


def other_bucket(bucket: Bucket) -> Bucket:
    return Bucket.ORIGINALS if bucket is Bucket.PUBLIC else Bucket.PUBLIC


def _is_deleted(asset: MediaAsset) -> bool:
    return asset.deleted_at is not None or asset.status is MediaStatus.DELETED


async def _load(session: AsyncSession, media_id: uuid.UUID) -> MediaAsset | None:
    """The asset as currently committed (identity-map copies are refreshed)."""
    asset: MediaAsset | None = await session.scalar(
        sa.select(MediaAsset)
        .where(MediaAsset.id == media_id)
        .execution_options(populate_existing=True)
    )
    return asset


# --- Uploads --------------------------------------------------------------------


async def admit_upload(user_id: uuid.UUID, *, settings: MediaSettings) -> None:
    """Count one upload request of ``user_id``; 429 ``rate_limited`` over the limit."""
    limiter = SlidingWindowRateLimiter(
        redis_manager.client,
        key_prefix=redis_manager.key_prefix,
        name=UPLOAD_LIMITER,
        limit=settings.uploads_per_window,
        window_seconds=settings.upload_window_seconds,
    )
    result = await limiter.hit(str(user_id))
    if not result.allowed:
        logger.info("media_upload_rate_limited", user_id=str(user_id))
        raise RateLimitedError(result.retry_after_seconds)


async def create_upload(
    session: AsyncSession,
    *,
    owner_id: uuid.UUID,
    purpose: MediaPurpose,
    content_type: str,
    byte_size: int,
    max_bytes: int | None = None,
) -> UploadTicket:
    """Register a ``pending_upload`` asset and sign its upload form (flushes, never commits).

    The form accepts exactly ``content_type`` and at most ``byte_size`` bytes,
    which may not exceed ``min(max_bytes, storage.max_upload_bytes)`` (else
    422 ``upload_too_large`` with that cap). Signing is a local computation;
    nothing is sent to the store.
    """
    if purpose not in CLIENT_UPLOAD_PURPOSES:
        raise UploadPurposeNotAllowedError
    try:
        media_type = normalize_content_type(content_type)
    except UnsupportedContentTypeError:
        raise UnsupportedUploadTypeError from None
    max_upload_bytes = object_storage.settings.max_upload_bytes
    if max_bytes is not None:
        max_upload_bytes = min(max_bytes, max_upload_bytes)
    if not 1 <= byte_size <= max_upload_bytes:
        raise UploadTooLargeError(max_upload_bytes)
    media_id = uuid7()
    # The key's date prefix and created_at agree, so every derivative key
    # (built from created_at) shares the original's prefix.
    now = datetime.now(UTC)
    key = build_upload_key(
        purpose=purpose.value,
        media_id=media_id,
        content_type=media_type,
        owner_id=owner_id,
        now=now,
    )
    upload = await object_storage.create_presigned_upload(
        key=key, content_type=media_type, max_bytes=byte_size
    )
    session.add(
        MediaAsset(
            id=media_id,
            owner_id=owner_id,
            purpose=purpose,
            status=MediaStatus.PENDING_UPLOAD,
            bucket=Bucket.ORIGINALS.value,
            object_key=key,
            content_type=media_type,
            byte_size=byte_size,
            created_at=now,
        )
    )
    await session.flush()
    logger.info("media_upload_requested", media_id=str(media_id), purpose=purpose.value)
    return UploadTicket(media_id=media_id, upload=upload, max_bytes=byte_size)


def _owned(asset: MediaAsset | None, *, owner_id: uuid.UUID, purpose: MediaPurpose) -> MediaAsset:
    if (
        asset is None
        or asset.owner_id != owner_id
        or asset.purpose is not purpose
        or _is_deleted(asset)
    ):
        raise MediaNotFoundError
    return asset


async def _promote(upload_key: str) -> ObjectInfo:
    """Promote the upload; recover the ingested copy of an earlier, uncommitted promotion."""
    try:
        return await object_storage.promote_upload(upload_key)
    except UploadNotFoundError:
        # Either nothing was uploaded, or an earlier request promoted the
        # upload (which deletes the upload key) but did not commit.
        existing = await object_storage.head_object(Bucket.ORIGINALS, ingested_key(upload_key))
        if existing is None:
            raise UploadMissingError from None
        if not 1 <= existing.size <= object_storage.settings.max_upload_bytes:
            raise UploadInvalidError from None
        return existing
    except InvalidUploadError:
        raise UploadInvalidError from None
    except UploadChangedError:
        raise UploadChangedConflictError from None


async def confirm_upload(
    session: AsyncSession,
    *,
    media_id: uuid.UUID,
    owner_id: uuid.UUID,
    purpose: MediaPurpose,
) -> MediaBrief:
    """Confirm the client's upload: promote it to ``ingested/`` and mark the asset ``uploaded``.

    The one service that owns its transactions (it wraps a storage side
    effect): it reads the asset and ends that transaction, promotes the
    upload with no transaction open, then sets ``status='uploaded'`` (and the
    ingested key and real size) with a ``WHERE status='pending_upload'``
    guard and commits. Call it on a session without pending work.

    Idempotent and safe to repeat or run concurrently: an asset that is
    already ``uploaded`` or ``processed`` is returned as it is, and a
    promotion that happened without being committed (a crash in between) is
    picked up from the ingested copy. An unknown asset, another owner's, one
    of another purpose, or a deleted one is 404 ``media_not_found``. Storage
    outcomes: nothing uploaded -> 422 ``upload_missing``; wrong type or size
    -> 422 ``upload_invalid``; overwritten during promotion -> 409
    ``upload_changed``.
    """
    asset = _owned(await _load(session, media_id), owner_id=owner_id, purpose=purpose)
    await session.commit()
    if asset.status in CONFIRMED_STATUSES:
        return _brief(asset)
    if asset.status is not MediaStatus.PENDING_UPLOAD:
        raise MediaNotFoundError
    upload_key = asset.object_key
    promoted = await _promote(upload_key)
    updated = await session.scalar(
        sa.update(MediaAsset)
        .where(MediaAsset.id == media_id, MediaAsset.status == MediaStatus.PENDING_UPLOAD)
        .values(
            status=MediaStatus.UPLOADED,
            object_key=promoted.key,
            byte_size=promoted.size,
            updated_at=sa.func.now(),
        )
        .returning(MediaAsset.id)
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    if updated is None:
        logger.info("media_upload_confirmed_concurrently", media_id=str(media_id))
    else:
        logger.info("media_upload_confirmed", media_id=str(media_id))
    asset = _owned(await _load(session, media_id), owner_id=owner_id, purpose=purpose)
    await session.commit()
    if asset.status not in CONFIRMED_STATUSES:
        raise MediaNotFoundError
    return _brief(asset)


# --- Reading --------------------------------------------------------------------


def _media_briefs_statement() -> sa.Select[Any]:
    return sa.select(
        MediaAsset.id,
        MediaAsset.owner_id,
        MediaAsset.purpose,
        MediaAsset.status,
        MediaAsset.content_type,
        MediaAsset.width,
        MediaAsset.height,
        MediaAsset.variants,
        MediaAsset.sha256,
        MediaAsset.phash,
        MediaAsset.dhash,
    ).where(
        MediaAsset.id == sa.any_(uuid_array_param("media_ids")),
        MediaAsset.deleted_at.is_(None),
        MediaAsset.status != MediaStatus.DELETED,
    )


# Built once and read as plain rows (no ORM entities): the feed and map read
# paths ask for the photos of every page.
_MEDIA_BRIEFS: Final = _media_briefs_statement()


async def get_media_briefs(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, MediaBrief]:
    """Briefs of the given assets; unknown and deleted assets are absent.

    An empty input runs no query.
    """
    wanted = list(set(ids))
    if not wanted:
        return {}
    rows = await session.execute(_MEDIA_BRIEFS, {"media_ids": wanted})
    return {
        row.id: MediaBrief(
            id=row.id,
            owner_id=row.owner_id,
            purpose=MediaPurpose(row.purpose),
            status=MediaStatus(row.status),
            content_type=row.content_type,
            width=row.width,
            height=row.height,
            variants=parse_variants(row.variants),
            sha256=row.sha256,
            phash=row.phash,
            dhash=row.dhash,
        )
        for row in rows
    }


_MEDIA_VARIANTS: Final = sa.select(MediaAsset.id, MediaAsset.variants).where(
    MediaAsset.id == sa.any_(uuid_array_param("media_ids")),
    MediaAsset.deleted_at.is_(None),
    MediaAsset.status != MediaStatus.DELETED,
)


async def get_media_variants(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, Mapping[str, VariantLocation]]:
    """The derivative locations (:attr:`MediaBrief.variants`) of the given assets;
    unknown and deleted assets are absent. One narrow query for pages that only
    need photo URLs (map points: hundreds per viewport)."""
    wanted = list(set(ids))
    if not wanted:
        return {}
    rows = await session.execute(_MEDIA_VARIANTS, {"media_ids": wanted})
    return {row.id: parse_variants(row.variants) for row in rows}


async def get_media_brief(session: AsyncSession, media_id: uuid.UUID) -> MediaBrief | None:
    """Brief of one asset, or ``None`` when it is unknown or deleted."""
    return (await get_media_briefs(session, [media_id])).get(media_id)


def _require_derived(location: VariantLocation) -> None:
    # Variants are written by processing only; anything outside derived/
    # (an EXIF-bearing original) must never be handed out.
    if not location.key.startswith(f"{KeySpace.DERIVED}/"):
        msg = "a variant must reference a derived/ object"
        raise ValueError(msg)


async def variant_url(
    brief: MediaBrief, name: str, *, ttl_seconds: int | None = None
) -> str | None:
    """URL of the derivative ``name``; ``None`` if the asset has no such derivative.

    Public-bucket derivatives get their public (CDN) URL; derivatives in the
    private bucket a presigned GET valid for ``ttl_seconds`` (default and
    maximum ``storage.presign_ttl_seconds``). Callers check that the caller
    may see the content before asking.
    """
    location = brief.variants.get(name)
    if location is None:
        return None
    _require_derived(location)
    if location.bucket is Bucket.PUBLIC:
        return object_storage.public_url(location.key)
    return await object_storage.presigned_download_url(
        Bucket.ORIGINALS, location.key, ttl_seconds=ttl_seconds
    )


# --- Visibility -----------------------------------------------------------------


def _engine(session: AsyncSession) -> AsyncEngine:
    bind = session.bind
    if isinstance(bind, AsyncEngine):
        return bind
    if isinstance(bind, AsyncConnection):
        return bind.engine
    msg = "set_visibility needs a session bound to an engine"
    raise RuntimeError(msg)


def _visibility_lock_key(media_id: uuid.UUID) -> tuple[int, int]:
    return _VISIBILITY_LOCK_CLASS, zlib.crc32(media_id.bytes) - _INT4_OFFSET


async def lock_visibility_until_transaction_end(session: AsyncSession, media_id: uuid.UUID) -> None:
    """Take the asset's visibility lock in ``session``'s current transaction.

    For writers of derivatives other than :func:`set_visibility` (media
    processing): the lock is held until the transaction ends (commit,
    rollback, lost connection), so writing the objects and committing
    ``variants`` under it can neither undo nor be undone by a concurrent
    move. Read the asset again after this call (sessions run READ COMMITTED,
    so the read sees every move committed before the lock was granted).
    Uses the session's own connection: no second pooled connection.
    """
    await session.execute(sa.select(sa.func.pg_advisory_xact_lock(*_visibility_lock_key(media_id))))


async def _unlock(connection: AsyncConnection, key: tuple[int, int]) -> bool:
    """Release the session-level lock ``key``; False if the connection is unusable."""
    try:
        await connection.rollback()
        await connection.execute(sa.select(sa.func.pg_advisory_unlock(*key)))
        await connection.commit()
    except Exception as exc:
        logger.warning("media_visibility_unlock_failed", error_type=type(exc).__name__)
        return False
    return True


@asynccontextmanager
async def _visibility_lock(
    session: AsyncSession, media_id: uuid.UUID
) -> AsyncIterator[AsyncSession]:
    """Serialise derivative writes of one asset across processes; yields the session to use.

    The caller's session first ends its transaction, which returns its
    connection to the pool. The lock is then a session-level advisory lock
    on one dedicated connection, and the yielded session runs on that same
    connection: a call needs exactly one pooled connection at a time (a lock
    connection plus a separate session connection would let concurrent
    calls exhaust the pool, each holding one connection while waiting for a
    second). The lock survives the commits made in the block and holds no
    row lock. It is released when the block ends; if the release cannot be
    made (cancellation, lost connection) the connection is invalidated
    instead of returned to the pool, which ends its database session and
    with it the lock, so a lock never leaks into the pool.
    """
    await session.commit()
    key = _visibility_lock_key(media_id)
    async with _engine(session).connect() as connection:
        released = False
        try:
            await connection.execute(sa.select(sa.func.pg_advisory_lock(*key)))
            await connection.commit()
            async with AsyncSession(
                bind=connection, expire_on_commit=False, autoflush=False
            ) as locked:
                yield locked
            released = await _unlock(connection, key)
        except Exception:
            released = await _unlock(connection, key)
            raise
        finally:
            if not released:
                await connection.invalidate()


async def _copy_variant(location: VariantLocation, target: Bucket) -> None:
    try:
        await object_storage.copy_object(
            location.bucket,
            location.key,
            target,
            content_type=DERIVATIVE_CONTENT_TYPE,
            cache_control=cache_control_for(target),
        )
    except ObjectNotFoundError:
        # A copy can only be missing at its source once a move committed;
        # accept it if the target already holds the object.
        if await object_storage.head_object(target, location.key) is None:
            raise


async def set_visibility(
    session: AsyncSession, media_id: uuid.UUID, visibility: ContentVisibility
) -> bool:
    """Move the asset's derivatives to the bucket ``visibility`` calls for.

    The bucket follows :func:`app.core.storage.derivative_bucket` (only
    ``observation`` and ``post`` media depend on the visibility). Steps:
    copy every derivative that is in the wrong bucket (same key), update
    ``variants`` (guarded against a concurrent change) and commit, then
    delete the variant keys from the other bucket, which also removes
    leftovers of an earlier interrupted move. Owns its transactions like
    :func:`confirm_upload`: call it on a session without pending work, after
    the content change itself was committed. No transaction is open during
    storage I/O.

    Idempotent and convergent: repeating a call (e.g. after a failed delete)
    finishes the move. Concurrent calls for one asset, and processing writing
    its derivatives, are serialised by an advisory lock, so opposite moves
    cannot interleave their copies and deletes; each call re-reads the asset
    under the lock. The lock cannot order *intents*, though: a caller making
    content public must re-check the content afterwards and call again with
    the private visibility if it has become private meanwhile (e.g. deleted
    while being published). Uses one pooled connection at a time (see
    :func:`_visibility_lock`).

    Returns whether derivatives were moved. A media without derivatives (not
    processed yet) has nothing to move. Deleted media are never made public
    (404 ``media_not_found``, as for unknown media).
    """
    async with _visibility_lock(session, media_id) as locked:
        asset = await _load(locked, media_id)
        await locked.commit()
        if asset is None:
            raise MediaNotFoundError
        target = derivative_bucket(asset.purpose.value, visibility)
        if target is Bucket.PUBLIC and _is_deleted(asset):
            raise MediaNotFoundError
        current = parse_variants(asset.variants)
        moves = {name: location for name, location in current.items() if location.bucket != target}
        placed = dict(current)
        for name, location in moves.items():
            await _copy_variant(location, target)
            placed[name] = VariantLocation(target, location.key)
        if moves:
            updated = await locked.scalar(
                sa.update(MediaAsset)
                .where(
                    MediaAsset.id == media_id,
                    MediaAsset.variants == {n: v.to_json() for n, v in current.items()},
                )
                .values(
                    variants={n: v.to_json() for n, v in placed.items()},
                    updated_at=sa.func.now(),
                )
                .returning(MediaAsset.id)
                .execution_options(synchronize_session=False)
            )
            await locked.commit()
            if updated is None:
                logger.warning("media_visibility_conflict", media_id=str(media_id))
                raise MediaChangedError
        await object_storage.delete_objects(
            other_bucket(target), [location.key for location in placed.values()]
        )
    if moves:
        logger.info(
            "media_visibility_changed",
            media_id=str(media_id),
            bucket=target.value,
            variants=sorted(moves),
        )
    return bool(moves)


# --- Attachment, discarding and garbage collection ----------------------------------


def _not_deleted() -> sa.ColumnElement[bool]:
    return sa.and_(MediaAsset.status != MediaStatus.DELETED, MediaAsset.deleted_at.is_(None))


async def mark_attached(session: AsyncSession, media_ids: Collection[uuid.UUID]) -> None:
    """Record that a post, message or avatar now references ``media_ids``.

    Call it in the transaction that inserts the reference. Sets
    ``attached_at`` (kept when already set) of every listed asset that is not
    deleted; the row locks serialise it with :func:`discard_unattached_media`.
    Raises :class:`MediaNotFoundError` when an asset is unknown or deleted (the
    caller rolls back).
    """
    wanted = set(media_ids)
    if not wanted:
        return
    attached = await session.scalars(
        sa.update(MediaAsset)
        .where(uuid_in(MediaAsset.id, wanted), _not_deleted())
        .values(
            attached_at=sa.func.coalesce(MediaAsset.attached_at, sa.func.now()),
            updated_at=sa.func.now(),
        )
        .returning(MediaAsset.id)
        .execution_options(synchronize_session=False)
    )
    if set(attached) != wanted:
        raise MediaNotFoundError


async def _discard(
    session: AsyncSession, media_ids: Iterable[uuid.UUID], *, unattached: bool
) -> int:
    wanted = set(media_ids)
    if not wanted:
        return 0
    conditions = [uuid_in(MediaAsset.id, wanted), MediaAsset.status != MediaStatus.DELETED]
    if unattached:
        conditions.append(MediaAsset.attached_at.is_(None))
    discarded = await session.scalars(
        sa.update(MediaAsset)
        .where(*conditions)
        .values(
            status=MediaStatus.DELETED,
            deleted_at=sa.func.coalesce(MediaAsset.deleted_at, sa.func.now()),
            updated_at=sa.func.now(),
        )
        .returning(MediaAsset.id)
        .execution_options(synchronize_session=False)
    )
    count = len(list(discarded))
    if count:
        logger.info("media_discarded", count=count, unattached_only=unattached)
    return count


async def discard_media(session: AsyncSession, media_ids: Iterable[uuid.UUID]) -> int:
    """Discard assets in the caller's transaction (status ``deleted``); no storage I/O.

    A discarded asset is never served again (briefs exclude it); its objects
    are removed by :func:`purge_discarded_media`. Returns how many changed.
    """
    return await _discard(session, media_ids, unattached=False)


async def discard_unattached_media(session: AsyncSession, media_ids: Collection[uuid.UUID]) -> int:
    """:func:`discard_media` restricted to assets nothing references (``attached_at`` NULL).

    One UPDATE: its row locks serialise it with :func:`mark_attached`, and the
    predicate is re-checked after a concurrent attach committed, so a failing
    request never discards media another request attached.
    """
    return await _discard(session, media_ids, unattached=True)


def _original_keys(asset: MediaAsset) -> set[str]:
    """The original's key and its counterpart in the other key space (upload or ingested)."""
    keys = {asset.object_key}
    uploads, ingested = f"{KeySpace.UPLOADS}/", f"{KeySpace.INGESTED}/"
    if asset.object_key.startswith(uploads):
        keys.add(ingested + asset.object_key.removeprefix(uploads))
    elif asset.object_key.startswith(ingested):
        keys.add(uploads + asset.object_key.removeprefix(ingested))
    return keys


def _derivative_keys(asset: MediaAsset) -> set[str]:
    """Every derivative key the asset may have: recorded ones and the deterministic ones."""
    keys = {location.key for location in parse_variants(asset.variants).values()}
    for name in VARIANT_NAMES:
        keys.add(
            build_derivative_key(
                purpose=asset.purpose.value,
                media_id=asset.id,
                variant=name,
                content_type=DERIVATIVE_CONTENT_TYPE,
                now=asset.created_at,
            )
        )
    return keys


async def _purge_discarded(session: AsyncSession, media_id: uuid.UUID) -> bool:
    async with _visibility_lock(session, media_id) as locked:
        asset = await _load(locked, media_id)
        await locked.commit()
        if asset is None or asset.status is not MediaStatus.DELETED or asset.objects_purged_at:
            return False
        # Every derivative key in both buckets (a leftover of an interrupted move, or of
        # data written before a purpose's placement changed) and the originals: one
        # request per bucket.
        derivatives = _derivative_keys(asset)
        await object_storage.delete_objects(Bucket.ORIGINALS, derivatives | _original_keys(asset))
        await object_storage.delete_objects(Bucket.PUBLIC, derivatives)
        await locked.execute(sa.delete(MediaEmbedding).where(MediaEmbedding.media_id == media_id))
        purged = await locked.scalar(
            sa.update(MediaAsset)
            .where(
                MediaAsset.id == media_id,
                MediaAsset.status == MediaStatus.DELETED,
                MediaAsset.objects_purged_at.is_(None),
            )
            .values(
                variants={},
                exif=None,
                captured_at=None,
                sha256=None,
                phash=None,
                dhash=None,
                objects_purged_at=sa.func.now(),
                updated_at=sa.func.now(),
            )
            .returning(MediaAsset.id)
            .execution_options(synchronize_session=False)
        )
        await locked.commit()
    return purged is not None


async def _batch_ids(
    session_factory: async_sessionmaker[AsyncSession],
    conditions: list[sa.ColumnElement[bool]],
    order: sa.ColumnElement[Any] | InstrumentedAttribute[Any],
    *,
    exclude: Collection[uuid.UUID],
    limit: int,
) -> list[uuid.UUID]:
    statement = sa.select(MediaAsset.id).where(*conditions)
    if exclude:
        statement = statement.where(sa.not_(uuid_in(MediaAsset.id, exclude)))
    async with session_factory() as session:
        return list(await session.scalars(statement.order_by(order, MediaAsset.id).limit(limit)))


async def purge_discarded_media(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    batch_size: int,
    max_batches: int = 50,
    media_ids: Collection[uuid.UUID] | None = None,
) -> int:
    """Delete the objects of discarded assets; returns how many assets were purged.

    Owns its transactions. For each discarded asset whose objects are not
    purged yet (only ``media_ids`` when given), under the asset's visibility
    lock: delete the original (and its upload/ingested counterpart) and every
    derivative key in BOTH buckets, delete its embeddings, and clear
    ``variants``, ``exif``, ``captured_at`` and the hashes while setting
    ``objects_purged_at``. Idempotent; the row stays (foreign key safety, no
    content-derived data). An asset whose purge fails is logged (error type
    only) and skipped until the next run.
    """
    conditions: list[sa.ColumnElement[bool]] = [
        MediaAsset.status == MediaStatus.DELETED,
        MediaAsset.objects_purged_at.is_(None),
    ]
    if media_ids is not None:
        if not media_ids:
            return 0
        conditions.append(uuid_in(MediaAsset.id, set(media_ids)))
    purged = 0
    skipped: set[uuid.UUID] = set()
    for _ in range(max_batches):
        batch = await _batch_ids(
            session_factory,
            conditions,
            MediaAsset.deleted_at,
            exclude=skipped,
            limit=batch_size,
        )
        for media_id in batch:
            try:
                async with session_factory() as session:
                    done = await _purge_discarded(session, media_id)
            except Exception as exc:
                logger.warning(
                    "media_purge_failed", media_id=str(media_id), error_type=type(exc).__name__
                )
                done = False
            if done:
                purged += 1
            else:
                skipped.add(media_id)
        if len(batch) < batch_size:
            break
    if purged:
        logger.info("media_objects_purged", count=purged)
    return purged


async def purge_original(
    session_factory: async_sessionmaker[AsyncSession], media_id: uuid.UUID
) -> bool:
    """Delete a processed asset's original; only its EXIF-free derivatives remain.

    Owns its transactions. Deletes the ``ingested/`` original and a leftover
    ``uploads/`` key, then clears ``exif`` and ``captured_at`` and sets
    ``original_purged_at``. Idempotent; returns False for an unknown, deleted
    or already purged asset and for one without complete derivatives (its
    original is still needed).
    """
    async with session_factory() as session:
        asset = await _load(session, media_id)
        await session.commit()
        if (
            asset is None
            or _is_deleted(asset)
            or asset.original_purged_at is not None
            or asset.status is not MediaStatus.PROCESSED
            or not set(VARIANT_NAMES) <= set(parse_variants(asset.variants))
        ):
            return False
        await object_storage.delete_objects(Bucket.ORIGINALS, _original_keys(asset))
        purged = await session.scalar(
            sa.update(MediaAsset)
            .where(MediaAsset.id == media_id, MediaAsset.original_purged_at.is_(None))
            .values(exif=None, captured_at=None, original_purged_at=sa.func.now())
            .returning(MediaAsset.id)
            .execution_options(synchronize_session=False)
        )
        await session.commit()
    if purged is not None:
        logger.info("media_original_purged", media_id=str(media_id))
    return purged is not None


async def owner_media_ids(
    session: AsyncSession, owner_id: uuid.UUID, *, after: uuid.UUID | None, limit: int
) -> list[uuid.UUID]:
    """At most ``limit`` media of ``owner_id`` that are not deleted, in id order after ``after``.

    The account erasure walks a deleted user's media with it (keyset by id).
    """
    statement = sa.select(MediaAsset.id).where(MediaAsset.owner_id == owner_id, _not_deleted())
    if after is not None:
        statement = statement.where(MediaAsset.id > after)
    rows = await session.scalars(statement.order_by(MediaAsset.id).limit(limit))
    return list(rows)


async def discard_orphaned_media(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    created_before: datetime,
    batch_size: int,
    max_batches: int = 50,
) -> int:
    """Discard post, message and avatar media never attached before ``created_before``.

    Owns its transactions: one batch of at most ``batch_size`` per
    transaction (``ix_media_assets_unattached``, rows locked ``SKIP LOCKED``),
    at most ``max_batches`` per call. Returns how many were discarded.
    """
    orphans = (
        sa.select(MediaAsset.id)
        .where(
            MediaAsset.attached_at.is_(None),
            MediaAsset.status != MediaStatus.DELETED,
            MediaAsset.purpose.in_(sorted(ATTACHABLE_PURPOSES)),
            MediaAsset.created_at < created_before,
        )
        .order_by(MediaAsset.created_at)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    discarded = 0
    for _ in range(max_batches):
        async with session_factory() as session:
            ids = list(
                await session.scalars(
                    sa.update(MediaAsset)
                    .where(MediaAsset.id.in_(orphans))
                    .values(
                        status=MediaStatus.DELETED,
                        deleted_at=sa.func.coalesce(MediaAsset.deleted_at, sa.func.now()),
                        updated_at=sa.func.now(),
                    )
                    .returning(MediaAsset.id)
                    .execution_options(synchronize_session=False)
                )
            )
            await session.commit()
        discarded += len(ids)
        if len(ids) < batch_size:
            break
    if discarded:
        logger.info("media_orphans_discarded", count=discarded)
    return discarded


async def purge_attached_originals(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    attached_before: datetime,
    batch_size: int,
    max_batches: int = 50,
) -> int:
    """:func:`purge_original` for attached post, message and avatar media.

    Selects assets attached before ``attached_before`` whose original is still
    stored (``ix_media_assets_original_pending``), batch by batch. Returns how
    many originals were purged; failures are logged (error type only) and
    retried on the next run.
    """
    conditions: list[sa.ColumnElement[bool]] = [
        MediaAsset.attached_at.is_not(None),
        MediaAsset.attached_at < attached_before,
        MediaAsset.original_purged_at.is_(None),
        MediaAsset.status != MediaStatus.DELETED,
        MediaAsset.purpose.in_(sorted(ATTACHABLE_PURPOSES)),
    ]
    purged = 0
    skipped: set[uuid.UUID] = set()
    for _ in range(max_batches):
        batch = await _batch_ids(
            session_factory,
            conditions,
            MediaAsset.attached_at,
            exclude=skipped,
            limit=batch_size,
        )
        for media_id in batch:
            try:
                done = await purge_original(session_factory, media_id)
            except Exception as exc:
                logger.warning(
                    "media_original_purge_failed",
                    media_id=str(media_id),
                    error_type=type(exc).__name__,
                )
                done = False
            if done:
                purged += 1
            else:
                skipped.add(media_id)
        if len(batch) < batch_size:
            break
    return purged
