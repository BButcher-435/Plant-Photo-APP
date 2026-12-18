"""Request flows of the account endpoints (``/account``; section 9.3 with 15.3 and 15.4).

Part of the API layer: the router calls these flows, which own their
transactions as a router does (services never commit). Password hashing,
content moderation and storage I/O always run between transactions, never
inside one.

Re-authentication (password change, freeze, deletion; decisions D43, D79),
in this order: the ``account-reauth`` limiter; a short read of the
candidate; the account's ``login-account`` budget (shared with login and
``/auth/reactivate``); Argon2 outside any transaction; 403
``invalid_password`` for a wrong password (never 401: the access token is
valid). The writing transaction locks the account first and re-checks the
status and the password hash it verified, so a concurrent credential change,
freeze, ban or deletion makes the slower request 403 as well.

Lock order of every account write (9.11): ``users`` -> ``refresh_tokens``
-> ``user_profiles`` -> ``user_settings`` -> ``observations``. Writes that
must not outlive an account deletion start with
:func:`lock_active_account`.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.core.errors import ContentRejectedError, ValidationError
from app.core.moderation import (
    ContentModerationPipeline,
    ContentSurface,
    TextSubject,
    require_allowed_image,
    require_allowed_text,
)
from app.core.redis import redis_manager
from app.core.security import AccessTokenDenylist
from app.core.storage import Bucket
from app.events.events import UserDeleted
from app.events.outbox import record_event
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.auth.service import (
    AccountProfile,
    AuthRateLimits,
    AuthToolkit,
    ReauthCandidate,
    TokenGrant,
    TokenRevokedError,
)
from app.modules.media import service as media_service
from app.modules.media.enums import MediaPurpose
from app.modules.media.processing import ImageRejected, image_subject, process_media
from app.modules.observations import service as observations_service
from app.modules.settings import service as settings_service

logger = structlog.get_logger(__name__)

# Profile fields moderated as identity (shown wherever the user appears) and as profile text.
IDENTITY_FIELDS: Final = frozenset({"username", "display_name"})
PROFILE_TEXT_FIELDS: Final = frozenset({"bio", "location_label"})


class InvalidImageError(ValidationError):
    default_code = "invalid_image"
    default_detail = (
        "The photo cannot be used: it is damaged, too small, too large or of an unsupported format."
    )


class AvatarNotPublishedError(RuntimeError):
    """The avatar's thumbnail is not in the public bucket after its move (a defect)."""


@dataclass(frozen=True, slots=True)
class Caller:
    """The authenticated caller of an account endpoint."""

    user_id: uuid.UUID
    jti: uuid.UUID
    expires_at: datetime


async def lock_active_account(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Lock the ``users`` row first (lock order) and require an active account.

    An account frozen, banned or deleted since the request was authenticated
    is 401 ``token_revoked``: nothing may be written for it any more (an
    account deletion deleted the rows this write would recreate).
    """
    if await auth_service.lock_account(session, user_id) is not UserStatus.ACTIVE:
        raise TokenRevokedError


async def end_current_session(caller: Caller, settings: Settings) -> None:
    """After a committed credential or status change: invalidate the cached auth
    state and denylist the access token of this request."""
    await auth_service.invalidate_auth_state(caller.user_id, settings=settings.security)
    denylist = AccessTokenDenylist(redis_manager.client, key_prefix=redis_manager.key_prefix)
    await denylist.revoke(caller.jti, caller.expires_at)


async def current_profile(session: AsyncSession, user_id: uuid.UUID) -> AccountProfile:
    """The caller's account in a short read; 401 ``token_revoked`` once it is gone."""
    async with session.begin():
        profile = await auth_service.get_account_profile(session, user_id)
    if profile is None:
        raise TokenRevokedError
    return profile


# --- Re-authentication --------------------------------------------------------------------------


async def reauthenticate(
    session: AsyncSession,
    *,
    settings: Settings,
    toolkit: AuthToolkit,
    user_id: uuid.UUID,
    password: str,
) -> ReauthCandidate:
    """Verify the caller's current password (module docstring); returns the verified candidate.

    429 ``rate_limited`` from ``account-reauth`` or the account's login
    budget; 403 ``invalid_password``; 401 ``token_revoked`` when the account
    is no longer active.
    """
    await auth_service.admit_reauth(user_id, settings=settings.account)
    async with session.begin():
        reauth = await auth_service.password_candidate(session, user_id)
    if reauth is None:
        raise TokenRevokedError
    limits = AuthRateLimits.from_redis_manager(settings.security)
    await limits.admit_account(account=reauth.account_key)
    check = await auth_service.check_password(toolkit, reauth.candidate, password)
    if not check.valid:
        logger.info("reauthentication_failed", user_id=str(user_id))
        raise auth_service.InvalidPasswordError
    return reauth


async def change_password(
    session: AsyncSession,
    *,
    settings: Settings,
    toolkit: AuthToolkit,
    caller: Caller,
    current_password: str,
    new_password: str,
) -> TokenGrant:
    """``POST /account/password``: every other session ends (decision D42).

    Re-authenticates, then 422 ``password_unchanged`` / ``weak_password``;
    the new hash is computed outside any transaction; one transaction locks
    the account (403 when it is no longer active or the hash changed
    meanwhile), stores the hash, revokes every refresh token and issues a new
    token family for the caller.
    """
    reauth = await reauthenticate(
        session,
        settings=settings,
        toolkit=toolkit,
        user_id=caller.user_id,
        password=current_password,
    )
    auth_service.check_new_password(
        toolkit, current_password=current_password, new_password=new_password, email=reauth.email
    )
    new_hash = await auth_service.hash_password(toolkit, new_password)
    async with session.begin():
        await auth_service.lock_reauthenticated(session, reauth.candidate)
        grant = await auth_service.change_password(
            session, toolkit, reauth.candidate, new_password_hash=new_hash
        )
    await end_current_session(caller, settings)
    return grant


async def freeze_account(
    session: AsyncSession,
    *,
    settings: Settings,
    toolkit: AuthToolkit,
    caller: Caller,
    password: str,
) -> None:
    """``POST /account/freeze``: the account is hidden everywhere until reactivated (D46)."""
    reauth = await reauthenticate(
        session, settings=settings, toolkit=toolkit, user_id=caller.user_id, password=password
    )
    async with session.begin():
        await auth_service.lock_reauthenticated(session, reauth.candidate)
        await auth_service.set_account_status(session, caller.user_id, UserStatus.FROZEN)
    await end_current_session(caller, settings)


async def delete_account(
    session: AsyncSession,
    *,
    settings: Settings,
    toolkit: AuthToolkit,
    caller: Caller,
    password: str,
) -> bool:
    """``POST /account/delete``: transaction 1 of the account deletion (9.10.1, D48).

    Tombstones the account, ends every session, deletes the profile (the
    username is free at once), the settings and the user's specialties,
    stops the unfinished observations and records ``user.deleted``; the
    ``account`` consumer erases the rest. Returns whether an event was
    recorded (the caller kicks the relay).
    """
    reauth = await reauthenticate(
        session, settings=settings, toolkit=toolkit, user_id=caller.user_id, password=password
    )
    async with session.begin():
        await auth_service.lock_reauthenticated(session, reauth.candidate)
        deleted_at = await auth_service.begin_account_deletion(session, caller.user_id)
        if deleted_at is not None:
            await settings_service.delete_user_settings(session, caller.user_id)
            await observations_service.stop_unfinished_observations(
                session, caller.user_id, now=deleted_at
            )
            record_event(session, UserDeleted(user_id=caller.user_id, deleted_at=deleted_at))
    await end_current_session(caller, settings)
    return deleted_at is not None


# --- Profile ------------------------------------------------------------------------------------


def _moderation_subjects(
    user_id: uuid.UUID, changes: Mapping[str, str | None]
) -> list[TextSubject]:
    """One subject per changed, non-null field: identity or profile surface (15.3)."""
    subjects: list[TextSubject] = []
    for name in sorted(changes):
        text = changes[name]
        if text is None:
            continue
        surface = ContentSurface.IDENTITY if name in IDENTITY_FIELDS else ContentSurface.PROFILE
        subjects.append(TextSubject(surface=surface, author_id=user_id, text=text))
    return subjects


async def update_profile(
    session: AsyncSession,
    *,
    pipeline: ContentModerationPipeline,
    user_id: uuid.UUID,
    fields: Mapping[str, str | None],
) -> AccountProfile:
    """``PATCH /account/profile`` with already validated ``fields``.

    Only fields whose value changes are moderated (``username`` and
    ``display_name`` as ``identity``, ``bio`` and ``location_label`` as
    ``profile``; a refusal or a review is 422 ``content_rejected``, an
    unreachable rule 503 ``moderation_unavailable``) and written, in one
    transaction after the account lock (409 ``username_taken``).
    """
    current = await current_profile(session, user_id)
    changed = {name: value for name, value in fields.items() if getattr(current, name) != value}
    if not changed:
        return current
    await require_allowed_text(pipeline, _moderation_subjects(user_id, changed))
    async with session.begin():
        await lock_active_account(session, user_id)
        await auth_service.update_profile(session, user_id, changed)
    return await current_profile(session, user_id)


# --- Avatar (15.4) ------------------------------------------------------------------------------


async def _discard_unattached(
    session_factory: async_sessionmaker[AsyncSession], media_id: uuid.UUID
) -> None:
    """Discard the request's media unless something attached it (best effort, own transaction)."""
    try:
        async with session_factory() as session:
            await media_service.discard_unattached_media(session, [media_id])
            await session.commit()
    except Exception as exc:
        logger.warning(
            "avatar_discard_failed", media_id=str(media_id), error_type=type(exc).__name__
        )


async def _purge_after_commit(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    attached: uuid.UUID | None,
    previous: uuid.UUID | None,
) -> None:
    """Delete the new avatar's original and the old avatar's objects now (best effort)."""
    try:
        if attached is not None:
            await media_service.purge_original(session_factory, attached)
        if previous is not None:
            await media_service.purge_discarded_media(
                session_factory, batch_size=1, max_batches=1, media_ids=[previous]
            )
    except Exception as exc:
        # The media garbage collection deletes them on its next tick.
        logger.warning("avatar_purge_failed", error_type=type(exc).__name__)


async def replace_avatar(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    pipeline: ContentModerationPipeline,
    settings: Settings,
    user_id: uuid.UUID,
    media_id: uuid.UUID,
) -> AccountProfile:
    """``PUT /account/avatar`` (decision D44 as amended by 15.4).

    1. The current avatar again: answered as it is (no processing, no moderation).
    2. Confirm the upload (Phase 2 errors), process it into the PRIVATE bucket
       without EXIF or embedding, commit. ``ImageRejected``: the media is
       discarded (unless attached), 422 ``invalid_image``.
    3. Image moderation (``profile``): refusal or review: discarded, 422
       ``content_rejected``; unavailable: 503, nothing discarded.
    4. Move the derivatives to the public bucket (a failure propagates; the
       media stays private and is not discarded).
    5. One transaction: account lock, ``replace_avatar`` with the public
       thumbnail key, ``mark_attached``, discard of the previous avatar.
    6. After the commit: the new original and the previous avatar's objects
       are deleted (best effort; the media GC is the fallback).
    """
    current = await current_profile(session, user_id)
    if current.avatar_media_id == media_id:
        return current
    await media_service.confirm_upload(
        session, media_id=media_id, owner_id=user_id, purpose=MediaPurpose.AVATAR
    )
    try:
        processed = await process_media(
            session,
            media_id,
            visibility=ContentVisibility.PRIVATE,
            settings=settings,
            store_exif=False,
            store_embedding=False,
        )
        await session.commit()
    except ImageRejected:
        await session.rollback()
        await _discard_unattached(session_factory, media_id)
        raise InvalidImageError from None
    try:
        await require_allowed_image(
            pipeline, image_subject(processed, surface=ContentSurface.PROFILE, author_id=user_id)
        )
    except ContentRejectedError:
        await _discard_unattached(session_factory, media_id)
        raise
    await media_service.set_visibility(session, media_id, ContentVisibility.PUBLIC)
    async with session.begin():
        brief = await media_service.get_media_brief(session, media_id)
    thumbnail = brief.variants.get(media_service.THUMBNAIL_VARIANT) if brief else None
    if thumbnail is None or thumbnail.bucket is not Bucket.PUBLIC:
        raise AvatarNotPublishedError
    try:
        async with session.begin():
            await lock_active_account(session, user_id)
            previous = await auth_service.replace_avatar(
                session, user_id, media_id=media_id, avatar_key=thumbnail.key
            )
            await media_service.mark_attached(session, [media_id])
            if previous is not None and previous != media_id:
                await media_service.discard_media(session, [previous])
    except (TokenRevokedError, media_service.MediaNotFoundError):
        await _discard_unattached(session_factory, media_id)
        raise
    replaced = previous if previous is not None and previous != media_id else None
    logger.info("avatar_replaced", user_id=str(user_id), media_id=str(media_id))
    await _purge_after_commit(session_factory, attached=media_id, previous=replaced)
    return await current_profile(session, user_id)


async def remove_avatar(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: uuid.UUID,
) -> None:
    """``DELETE /account/avatar``: idempotent; the previous avatar's objects go at once."""
    async with session.begin():
        await lock_active_account(session, user_id)
        previous = await auth_service.replace_avatar(
            session, user_id, media_id=None, avatar_key=None
        )
        if previous is not None:
            await media_service.discard_media(session, [previous])
    if previous is not None:
        logger.info("avatar_removed", user_id=str(user_id))
        await _purge_after_commit(session_factory, attached=None, previous=previous)
