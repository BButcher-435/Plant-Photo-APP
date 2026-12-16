"""S3 compatible object storage (RustFS in development, S3/R2 in production).

Buckets
-------
``originals`` (:attr:`Bucket.ORIGINALS`) is private: it has no bucket policy
at all (:meth:`ObjectStorage.ensure_buckets` removes any it finds) and its
objects are only ever served through short-lived presigned GET URLs. Its keys
live in three spaces (:class:`KeySpace`) that are never confused:

* ``uploads/...`` - the only keys a presigned POST form may target. They stay
  client writable until the form expires (a form can be replayed), so their
  bytes are never checked, trusted or served; the store expires leftovers.
* ``ingested/...`` - server-only copies made by
  :meth:`ObjectStorage.promote_upload` once the client confirms an upload.
  Hashing, duplicate detection, model evaluation and derivative generation
  read this immutable copy server-side; ``media_assets.object_key`` points to
  it. Originals may carry EXIF GPS coordinates, so they are never handed to a
  client: experts review EXIF-stripped private derivatives instead.
* ``derived/...`` - EXIF-stripped derivatives of content that is not public
  (direct messages, followers-only and private posts/observations).

``public`` (:attr:`Bucket.PUBLIC`) grants anonymous ``s3:GetObject`` on every
object (never listing) and is the origin a CDN fronts. It only receives
``derived/...`` objects of public content and system assets.

Derivatives
-----------
:func:`derivative_bucket` decides where the derivatives of an asset live. A
derivative has the same key (:func:`build_derivative_key`) in either bucket,
so a visibility change is a copy to the other bucket plus a delete. Private
derivatives are served with :meth:`ObjectStorage.presigned_download_url`
(short TTL), public ones with :meth:`ObjectStorage.public_url`.
``media_assets.variants`` records each derivative as
``{name: {"bucket": <Bucket value>, "key": <object key>}}``.

Endpoints
---------
Server-side requests go to ``settings.endpoint_url``. URLs handed to clients
are signed for ``settings.client_endpoint_url`` by a separate client: SigV4
signs the host, so a URL cannot be rewritten for another host afterwards.
Presigning is a local HMAC computation, so that client never needs to reach
the (possibly container-external) host itself.

Object keys are only built by the ``build_*_key`` functions below from
server-side values; no user supplied string ever becomes part of a key.
"""

from __future__ import annotations

import re
import uuid
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Final
from urllib.parse import quote

import aioboto3
import orjson
from aiobotocore.config import AioConfig
from botocore.exceptions import ClientError

from app.core.config import StorageSettings
from app.core.enums import ContentVisibility

# Accepted upload media types and the file extension stored in the key.
IMAGE_CONTENT_TYPES: Final = MappingProxyType(
    {
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
        "image/heic": "heic",
    }
)
_CONTENT_TYPES_BY_EXTENSION: Final = MappingProxyType(
    {extension: media_type for media_type, extension in IMAGE_CONTENT_TYPES.items()}
)

# Health probes must fail within the readiness budget instead of retrying
# with backoff: one attempt, short connect/read timeouts.
PROBE_TIMEOUT_SECONDS: Final = 0.5
# Objects left under uploads/ (never confirmed, or a replayed form) are
# removed by the store after this many days (S3 lifecycle granularity).
UPLOAD_EXPIRY_DAYS: Final = 1

_NAME_PATTERN = r"[a-z][a-z0-9_]{0,31}"
_NAME = re.compile(_NAME_PATTERN)
_UUID_PATTERN = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_EXTENSION_PATTERN = "|".join(IMAGE_CONTENT_TYPES.values())
_DEFAULT_REGION = "us-east-1"
_NOT_FOUND_STATUS = 404
_PRECONDITION_FAILED_STATUS = 412
# Error codes S3 compatible stores use for a missing key.
_MISSING_KEY_CODES = frozenset({"NoSuchKey", "NotFound", "404"})
# Server-side downloads are streamed in chunks of this size, so an object
# larger than the caller's limit is never held in memory as a whole.
_DOWNLOAD_CHUNK_BYTES = 1024 * 1024


class Bucket(StrEnum):
    ORIGINALS = "originals"
    PUBLIC = "public"


class KeySpace(StrEnum):
    """Top-level key prefix; it decides who can write an object."""

    # Client writable through presigned POST forms (originals bucket).
    UPLOADS = "uploads"
    # Server-only copies of confirmed uploads (originals bucket).
    INGESTED = "ingested"
    # Server-generated derivatives (bucket chosen by derivative_bucket).
    DERIVED = "derived"


# The part of an upload key that its ingested copy keeps.
_UPLOAD_KEY = re.compile(
    rf"{KeySpace.UPLOADS}/(?P<path>{_NAME_PATTERN}/[0-9]{{4}}/[0-9]{{2}}/"
    rf"(?:{_UUID_PATTERN}|system)/{_UUID_PATTERN}\.(?P<extension>{_EXTENSION_PATTERN}))"
)

# Media purposes (app.modules.media.enums.MediaPurpose values; core does not
# import modules) by the audience of their derivatives.
_PUBLIC_PURPOSES: Final = frozenset(
    {"avatar", "species_reference", "badge_icon", "contest_cover", "event_gallery"}
)
_VISIBILITY_SCOPED_PURPOSES: Final = frozenset({"observation", "post"})
_PRIVATE_PURPOSES: Final = frozenset({"message"})


class StorageNotInitializedError(RuntimeError):
    """Raised when storage is used before ``ObjectStorage.init`` was called."""


class UnsupportedContentTypeError(ValueError):
    """The media type is not in :data:`IMAGE_CONTENT_TYPES`."""


class UploadNotFoundError(LookupError):
    """The client never uploaded the object (or it was already promoted)."""


class UploadChangedError(RuntimeError):
    """The upload was overwritten while it was being promoted; retry or reject."""


class InvalidUploadError(ValueError):
    """The uploaded object violates the upload policy (type or size)."""


class ObjectNotFoundError(LookupError):
    """The object does not exist (``get_object_bytes``, ``copy_object``)."""


class ObjectTooLargeError(ValueError):
    """The object is larger than the caller allows (``get_object_bytes``)."""


def normalize_content_type(content_type: str) -> str:
    """Lower-cased media type without parameters; raises if not allowed."""
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type not in IMAGE_CONTENT_TYPES:
        msg = f"unsupported content type: {media_type!r}"
        raise UnsupportedContentTypeError(msg)
    return media_type


def _require_name(kind: str, value: str) -> str:
    if not _NAME.fullmatch(value):
        msg = f"invalid object key {kind}: {value!r}"
        raise ValueError(msg)
    return value


def _object_path(
    *,
    purpose: str,
    media_id: uuid.UUID,
    owner_id: uuid.UUID | None,
    now: datetime | None,
) -> str:
    # The date prefix spreads keys for listing/lifecycle rules; the owner
    # segment records whose object it is (KVKK erasure can verify by key).
    _require_name("purpose", purpose)
    timestamp = (now or datetime.now(UTC)).astimezone(UTC)
    owner = str(owner_id) if owner_id is not None else "system"
    return f"{purpose}/{timestamp:%Y}/{timestamp:%m}/{owner}/{media_id}"


def build_upload_key(
    *,
    purpose: str,
    media_id: uuid.UUID,
    content_type: str,
    owner_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> str:
    """``uploads/<purpose>/<yyyy>/<mm>/<owner_id|system>/<media_id>.<ext>``.

    The client-writable key a presigned POST form targets.
    """
    extension = IMAGE_CONTENT_TYPES[normalize_content_type(content_type)]
    path = _object_path(purpose=purpose, media_id=media_id, owner_id=owner_id, now=now)
    return f"{KeySpace.UPLOADS}/{path}.{extension}"


def ingested_key(upload_key: str) -> str:
    """The server-only key an upload is promoted to: same path under ``ingested/``."""
    match = _UPLOAD_KEY.fullmatch(upload_key)
    if match is None:
        msg = f"not an upload key: {upload_key!r}"
        raise ValueError(msg)
    return f"{KeySpace.INGESTED}/{match['path']}"


def build_derivative_key(
    *,
    purpose: str,
    media_id: uuid.UUID,
    variant: str,
    content_type: str,
    owner_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> str:
    """``derived/<purpose>/<yyyy>/<mm>/<owner_id|system>/<media_id>/<variant>.<ext>``.

    ``now`` should be the asset's creation time so every derivative of one
    asset shares the original's prefix.
    """
    _require_name("variant", variant)
    extension = IMAGE_CONTENT_TYPES[normalize_content_type(content_type)]
    path = _object_path(purpose=purpose, media_id=media_id, owner_id=owner_id, now=now)
    return f"{KeySpace.DERIVED}/{path}/{variant}.{extension}"


def derivative_bucket(purpose: str, visibility: ContentVisibility | None) -> Bucket:
    """The bucket that holds the derivatives of a media asset.

    * ``message`` - always the private bucket, whatever ``visibility`` says:
      a direct message is never public.
    * ``observation``, ``post`` - public only for ``ContentVisibility.PUBLIC``
      content; followers-only and private content stays in the private bucket
      (under ``derived/``) and is served through short-lived presigned GET
      URLs, so access can be checked per request and expires.
    * ``avatar``, ``species_reference``, ``badge_icon``, ``contest_cover``,
      ``event_gallery`` - public by nature.

    Unknown purposes raise :class:`ValueError` so that a new purpose cannot
    silently become world-readable.
    """
    if purpose in _PRIVATE_PURPOSES:
        return Bucket.ORIGINALS
    if purpose in _PUBLIC_PURPOSES:
        return Bucket.PUBLIC
    if purpose in _VISIBILITY_SCOPED_PURPOSES:
        if visibility is None:
            msg = f"derivatives of {purpose!r} media need the content visibility"
            raise ValueError(msg)
        return Bucket.PUBLIC if visibility == ContentVisibility.PUBLIC else Bucket.ORIGINALS
    msg = f"unknown media purpose: {purpose!r}"
    raise ValueError(msg)


def public_read_policy(bucket_name: str) -> dict[str, Any]:
    """Bucket policy granting anonymous read of objects (never listing)."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "PublicReadGetObject",
                "Effect": "Allow",
                "Principal": "*",
                "Action": ["s3:GetObject"],
                "Resource": [f"arn:aws:s3:::{bucket_name}/*"],
            }
        ],
    }


def originals_lifecycle() -> dict[str, Any]:
    """Lifecycle of the originals bucket: unconfirmed uploads expire.

    Promotion deletes the upload key, so anything left under ``uploads/`` is
    an upload that was never confirmed (or a replay of a used form).
    """
    return {
        "Rules": [
            {
                "ID": "expire-unconfirmed-uploads",
                "Status": "Enabled",
                "Filter": {"Prefix": f"{KeySpace.UPLOADS}/"},
                "Expiration": {"Days": UPLOAD_EXPIRY_DAYS},
                "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": UPLOAD_EXPIRY_DAYS},
            }
        ]
    }


@dataclass(frozen=True, slots=True)
class PresignedUpload:
    """Browser/mobile form upload: POST ``fields`` + the file to ``url``."""

    url: str
    fields: dict[str, str]
    key: str
    content_type: str
    max_bytes: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class ObjectInfo:
    key: str
    size: int
    content_type: str | None
    etag: str | None
    last_modified: datetime | None


def _error_code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def _http_status(exc: ClientError) -> int | None:
    status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return int(status) if status is not None else None


def _client_config(
    settings: StorageSettings,
    *,
    retries: dict[str, Any],
    connect_timeout: float,
    read_timeout: float,
) -> AioConfig:
    return AioConfig(
        signature_version="s3v4",
        s3={"addressing_style": settings.addressing_style},
        retries=retries,
        connect_timeout=connect_timeout,
        read_timeout=read_timeout,
        # Only send/validate checksums when the API requires them: newer
        # botocore defaults are not supported by every S3 compatible store.
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
    )


def _validated_ttl(requested: int | None, maximum: int) -> int:
    ttl = maximum if requested is None else requested
    if not 1 <= ttl <= maximum:
        msg = f"ttl_seconds must be within 1..{maximum}"
        raise ValueError(msg)
    return ttl


class ObjectStorage:
    """Per-process S3 access.

    Three clients share one lifecycle: the main client (server-side I/O, with
    retries), the presign client (signs URLs for the client-facing endpoint,
    never sends a request) and the probe client (health checks, fail fast).
    """

    def __init__(self) -> None:
        self._stack: AsyncExitStack | None = None
        self._client: Any = None
        self._presign_client: Any = None
        self._probe_client: Any = None
        self._settings: StorageSettings | None = None
        # Client stacks inherited across fork(), kept referenced so that the
        # HTTP sessions' finalizers never close (or, over TLS, shut down)
        # connections the parent still uses.
        self._abandoned: list[AsyncExitStack] = []

    @property
    def is_initialized(self) -> bool:
        return self._client is not None

    def reset_after_fork(self) -> None:
        """Forget the clients without closing them (forked child).

        Their HTTP connections are shared with the parent and bound to its
        event loop; :meth:`init` then creates fresh clients.
        """
        if self._stack is not None:
            self._abandoned.append(self._stack)
        self._stack = None
        self._client = None
        self._presign_client = None
        self._probe_client = None
        self._settings = None

    async def init(self, settings: StorageSettings) -> None:
        if self._client is not None:
            return
        session = aioboto3.Session()
        credentials = {
            "region_name": settings.region,
            "aws_access_key_id": settings.access_key.get_secret_value(),
            "aws_secret_access_key": settings.secret_key.get_secret_value(),
        }
        main_config = _client_config(
            settings,
            retries={"max_attempts": 3, "mode": "standard"},
            connect_timeout=5,
            read_timeout=30,
        )
        probe_config = _client_config(
            settings,
            retries={"total_max_attempts": 1, "mode": "standard"},
            connect_timeout=PROBE_TIMEOUT_SECONDS,
            read_timeout=PROBE_TIMEOUT_SECONDS,
        )
        stack = AsyncExitStack()
        try:
            client = await stack.enter_async_context(
                session.client(
                    "s3", endpoint_url=settings.endpoint_url, config=main_config, **credentials
                )
            )
            presign_client = client
            if settings.client_endpoint_url != settings.endpoint_url:
                presign_client = await stack.enter_async_context(
                    session.client(
                        "s3",
                        endpoint_url=settings.client_endpoint_url,
                        config=main_config,
                        **credentials,
                    )
                )
            probe_client = await stack.enter_async_context(
                session.client(
                    "s3", endpoint_url=settings.endpoint_url, config=probe_config, **credentials
                )
            )
        except BaseException:
            await stack.aclose()
            raise
        self._stack = stack
        self._client = client
        self._presign_client = presign_client
        self._probe_client = probe_client
        self._settings = settings

    async def close(self) -> None:
        if self._stack is not None:
            await self._stack.aclose()
        self._stack = None
        self._client = None
        self._presign_client = None
        self._probe_client = None
        self._settings = None

    @property
    def settings(self) -> StorageSettings:
        if self._settings is None:
            msg = "ObjectStorage.init() has not been called"
            raise StorageNotInitializedError(msg)
        return self._settings

    @property
    def client(self) -> Any:
        """The main client (server-side requests against ``endpoint_url``)."""
        if self._client is None:
            msg = "ObjectStorage.init() has not been called"
            raise StorageNotInitializedError(msg)
        return self._client

    @property
    def _signer(self) -> Any:
        if self._presign_client is None:
            msg = "ObjectStorage.init() has not been called"
            raise StorageNotInitializedError(msg)
        return self._presign_client

    def bucket_name(self, bucket: Bucket) -> str:
        if bucket is Bucket.ORIGINALS:
            return self.settings.originals_bucket
        return self.settings.public_bucket

    async def ensure_buckets(self) -> None:
        """Create missing buckets and (re)assert their configuration.

        Idempotent. The public-read policy is (re)applied to the public bucket,
        and any policy on the originals bucket is removed: bootstrap re-asserts
        that originals are private even if someone opened them up by hand.
        The originals bucket's lifecycle configuration is owned by this method
        (it is replaced): unconfirmed uploads expire after
        ``UPLOAD_EXPIRY_DAYS``, so abandoned photos with EXIF GPS do not linger.
        """
        for bucket in Bucket:
            await self._ensure_bucket(self.bucket_name(bucket))
        public = self.bucket_name(Bucket.PUBLIC)
        originals = self.bucket_name(Bucket.ORIGINALS)
        await self.client.put_bucket_policy(
            Bucket=public, Policy=orjson.dumps(public_read_policy(public)).decode()
        )
        try:
            await self.client.delete_bucket_policy(Bucket=originals)
        except ClientError as exc:
            # S3 answers 204 when there is no policy; some S3 compatible
            # stores answer NoSuchBucketPolicy instead. Both mean "private".
            if _error_code(exc) != "NoSuchBucketPolicy":
                raise
        await self.client.put_bucket_lifecycle_configuration(
            Bucket=originals, LifecycleConfiguration=originals_lifecycle()
        )

    async def _ensure_bucket(self, name: str) -> None:
        try:
            await self.client.head_bucket(Bucket=name)
        except ClientError as exc:
            if _http_status(exc) != _NOT_FOUND_STATUS:
                raise
        else:
            return
        params: dict[str, Any] = {"Bucket": name}
        if self.settings.region != _DEFAULT_REGION:
            params["CreateBucketConfiguration"] = {"LocationConstraint": self.settings.region}
        try:
            await self.client.create_bucket(**params)
        except ClientError as exc:
            # Lost a creation race against another bootstrapper: fine.
            if _error_code(exc) != "BucketAlreadyOwnedByYou":
                raise

    async def create_presigned_upload(
        self,
        *,
        key: str,
        content_type: str,
        max_bytes: int | None = None,
        ttl_seconds: int | None = None,
    ) -> PresignedUpload:
        """Presigned POST form for ``key`` in the originals bucket.

        ``key`` must come from :func:`build_upload_key`: a form can never
        target ingested originals or derivatives. The signed policy pins the
        key, the exact ``Content-Type`` (matching the key's extension) and the
        allowed size range. A form can be replayed until it expires
        (``upload_presign_ttl_seconds`` at most), which is why uploads are
        promoted to a server-only key before anything reads them.
        """
        match = _UPLOAD_KEY.fullmatch(key)
        if match is None:
            msg = "presigned uploads may only target keys built by build_upload_key"
            raise ValueError(msg)
        media_type = normalize_content_type(content_type)
        if IMAGE_CONTENT_TYPES[media_type] != match["extension"]:
            msg = f"content type {media_type!r} does not match the key extension"
            raise ValueError(msg)
        limit = self.settings.max_upload_bytes if max_bytes is None else max_bytes
        if not 1 <= limit <= self.settings.max_upload_bytes:
            msg = f"max_bytes must be within 1..{self.settings.max_upload_bytes}"
            raise ValueError(msg)
        ttl = _validated_ttl(ttl_seconds, self.settings.upload_presign_ttl_seconds)
        expires_at = datetime.now(UTC) + timedelta(seconds=ttl)
        post = await self._signer.generate_presigned_post(
            Bucket=self.bucket_name(Bucket.ORIGINALS),
            Key=key,
            Fields={"Content-Type": media_type},
            Conditions=[{"Content-Type": media_type}, ["content-length-range", 1, limit]],
            ExpiresIn=ttl,
        )
        return PresignedUpload(
            url=str(post["url"]),
            fields={str(name): str(value) for name, value in post["fields"].items()},
            key=key,
            content_type=media_type,
            max_bytes=limit,
            expires_at=expires_at,
        )

    async def presigned_download_url(
        self, bucket: Bucket, key: str, *, ttl_seconds: int | None = None
    ) -> str:
        """Short-lived GET URL (ingested originals, private derivatives).

        ``ttl_seconds`` defaults to, and may not exceed, ``presign_ttl_seconds``.
        Client-writable ``uploads/`` keys are refused: their bytes may differ
        from what was checked, so they are never served.
        """
        if bucket is Bucket.ORIGINALS and key.startswith(f"{KeySpace.UPLOADS}/"):
            msg = "client-writable upload keys are never served; promote the upload first"
            raise ValueError(msg)
        ttl = _validated_ttl(ttl_seconds, self.settings.presign_ttl_seconds)
        url = await self._signer.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket_name(bucket), "Key": key},
            ExpiresIn=ttl,
        )
        return str(url)

    def public_url(self, key: str) -> str:
        """Anonymous URL of an object in the public bucket (CDN if configured)."""
        settings = self.settings
        quoted = quote(key, safe="/")
        if settings.public_base_url:
            return f"{settings.public_base_url.rstrip('/')}/{quoted}"
        endpoint = settings.client_endpoint_url
        if endpoint:
            return f"{endpoint.rstrip('/')}/{settings.public_bucket}/{quoted}"
        return f"https://{settings.public_bucket}.s3.{settings.region}.amazonaws.com/{quoted}"

    async def promote_upload(self, upload_key: str) -> ObjectInfo:
        """Move a confirmed upload to its server-only ``ingested/`` key.

        The upload's metadata is checked against the upload policy, then the
        object is copied with ``CopySourceIfMatch`` on the ETag that was
        checked, so a replayed form that overwrites the upload in between makes
        the copy fail (:class:`UploadChangedError`) instead of smuggling in
        unchecked bytes. The client-writable key is deleted afterwards; a later
        replay of the form only creates an orphan under ``uploads/`` (expired
        by :func:`originals_lifecycle`) and never touches the ingested copy.

        Returns the metadata of the ingested object; its ETag pins the exact
        bytes every later check and derivative is computed from.
        """
        destination = ingested_key(upload_key)
        expected_type = _CONTENT_TYPES_BY_EXTENSION[upload_key.rsplit(".", 1)[1]]
        source = await self.head_object(Bucket.ORIGINALS, upload_key)
        if source is None:
            raise UploadNotFoundError(upload_key)
        # The presigned policy already enforces both; checked again so a store
        # that ignores POST policy conditions cannot let anything through.
        actual_type = (source.content_type or "").split(";", 1)[0].strip().lower()
        if actual_type != expected_type:
            msg = f"upload has content type {source.content_type!r}, expected {expected_type!r}"
            raise InvalidUploadError(msg)
        if not 1 <= source.size <= self.settings.max_upload_bytes:
            msg = f"upload size {source.size} is outside 1..{self.settings.max_upload_bytes}"
            raise InvalidUploadError(msg)
        if source.etag is None:
            msg = "the storage did not return an ETag for the upload"
            raise UploadChangedError(msg)

        bucket = self.bucket_name(Bucket.ORIGINALS)
        try:
            await self.client.copy_object(
                Bucket=bucket,
                Key=destination,
                CopySource={"Bucket": bucket, "Key": upload_key},
                CopySourceIfMatch=f'"{source.etag}"',
                MetadataDirective="COPY",
            )
        except ClientError as exc:
            status = _http_status(exc)
            if status == _PRECONDITION_FAILED_STATUS or _error_code(exc) == "PreconditionFailed":
                raise UploadChangedError(upload_key) from exc
            if status == _NOT_FOUND_STATUS:
                raise UploadNotFoundError(upload_key) from exc
            raise
        await self.client.delete_object(Bucket=bucket, Key=upload_key)

        promoted = await self.head_object(Bucket.ORIGINALS, destination)
        if promoted is None:
            msg = f"ingested copy {destination!r} is missing right after the copy"
            raise UploadNotFoundError(msg)
        return promoted

    async def put_object(
        self,
        bucket: Bucket,
        key: str,
        body: bytes,
        *,
        content_type: str,
        cache_control: str | None = None,
    ) -> None:
        params: dict[str, Any] = {
            "Bucket": self.bucket_name(bucket),
            "Key": key,
            "Body": body,
            "ContentType": content_type,
        }
        if cache_control is not None:
            params["CacheControl"] = cache_control
        await self.client.put_object(**params)

    async def head_object(self, bucket: Bucket, key: str) -> ObjectInfo | None:
        """Object metadata, or ``None`` if the object does not exist."""
        try:
            response = await self.client.head_object(Bucket=self.bucket_name(bucket), Key=key)
        except ClientError as exc:
            if _http_status(exc) == _NOT_FOUND_STATUS:
                return None
            raise
        etag = response.get("ETag")
        content_type = response.get("ContentType")
        last_modified = response.get("LastModified")
        return ObjectInfo(
            key=key,
            size=int(response["ContentLength"]),
            content_type=str(content_type) if content_type is not None else None,
            etag=str(etag).strip('"') if etag is not None else None,
            last_modified=last_modified if isinstance(last_modified, datetime) else None,
        )

    async def delete_object(self, bucket: Bucket, key: str) -> None:
        """Delete an object; deleting a missing object is not an error."""
        await self.client.delete_object(Bucket=self.bucket_name(bucket), Key=key)

    async def get_object_bytes(self, bucket: Bucket, key: str, *, max_bytes: int) -> bytes:
        """The whole object, read server-side (image processing reads ``ingested/``).

        Objects larger than ``max_bytes`` raise :class:`ObjectTooLargeError`:
        the declared ``Content-Length`` is checked before the body is read,
        and the streamed body is cut off one byte past the limit, so a wrong
        or missing length cannot make the process buffer more. A missing
        object raises :class:`ObjectNotFoundError`. Client-writable
        ``uploads/`` keys are refused: their bytes are never read or trusted
        (promote the upload first).
        """
        if max_bytes < 1:
            msg = "max_bytes must be >= 1"
            raise ValueError(msg)
        if bucket is Bucket.ORIGINALS and key.startswith(f"{KeySpace.UPLOADS}/"):
            msg = "client-writable upload keys are never read; promote the upload first"
            raise ValueError(msg)
        try:
            response = await self.client.get_object(Bucket=self.bucket_name(bucket), Key=key)
        except ClientError as exc:
            if _http_status(exc) == _NOT_FOUND_STATUS or _error_code(exc) in _MISSING_KEY_CODES:
                raise ObjectNotFoundError(key) from exc
            raise
        too_large = f"object {key!r} exceeds the limit of {max_bytes} bytes"
        stream = response["Body"]
        # Exiting the context releases the HTTP response (also when cut off early).
        async with stream:
            declared = response.get("ContentLength")
            if declared is not None and int(declared) > max_bytes:
                raise ObjectTooLargeError(too_large)
            chunks: list[bytes] = []
            received = 0
            while received <= max_bytes:
                chunk = await stream.read(min(_DOWNLOAD_CHUNK_BYTES, max_bytes + 1 - received))
                if not chunk:
                    break
                chunks.append(chunk)
                received += len(chunk)
        if received > max_bytes:
            raise ObjectTooLargeError(too_large)
        return b"".join(chunks)

    async def copy_object(
        self,
        source: Bucket,
        key: str,
        destination: Bucket,
        *,
        content_type: str,
        cache_control: str | None = None,
    ) -> None:
        """Server-side copy of a derivative to the other bucket, under the same key.

        A visibility change moves derivatives between buckets (copy, then
        delete the source once nothing references it). Only ``derived/`` keys
        are accepted, so an original (EXIF GPS) or a client-writable upload
        can never be copied into the public bucket. The copy's metadata is
        replaced: ``content_type`` and ``cache_control`` (e.g. ``public,
        max-age=3600`` for the public bucket) are set on it. A missing source
        raises :class:`ObjectNotFoundError`.
        """
        if source is destination:
            msg = "copy_object copies between the two buckets; source and destination are equal"
            raise ValueError(msg)
        if not key.startswith(f"{KeySpace.DERIVED}/"):
            msg = f"only {KeySpace.DERIVED}/ objects are copied between buckets"
            raise ValueError(msg)
        params: dict[str, Any] = {
            "Bucket": self.bucket_name(destination),
            "Key": key,
            "CopySource": {"Bucket": self.bucket_name(source), "Key": key},
            "MetadataDirective": "REPLACE",
            "ContentType": content_type,
        }
        if cache_control is not None:
            params["CacheControl"] = cache_control
        try:
            await self.client.copy_object(**params)
        except ClientError as exc:
            if _http_status(exc) == _NOT_FOUND_STATUS or _error_code(exc) in _MISSING_KEY_CODES:
                raise ObjectNotFoundError(key) from exc
            raise

    async def ping(self) -> None:
        """Check credentials and that both buckets are reachable (fail fast).

        Uses the probe client: a single attempt with short timeouts, so a
        storage outage is reported within the readiness budget instead of
        after botocore's retry backoff. Sequential on purpose: a caller's
        timeout then cancels the request in flight, instead of leaving
        orphaned child tasks behind against a client that is being closed.
        """
        if self._probe_client is None:
            msg = "ObjectStorage.init() has not been called"
            raise StorageNotInitializedError(msg)
        for bucket in Bucket:
            await self._probe_client.head_bucket(Bucket=self.bucket_name(bucket))


object_storage = ObjectStorage()
