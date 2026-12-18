"""Settings and account API (prefix-less, tags ``settings``).

Routes (Phase 4 section 9 with 15.3, 15.4, 15.6 and 15.9):

* ``GET|PATCH /settings``: privacy and interface preferences; leaving a
  ``private`` profile accepts every pending follow request;
* ``POST /settings/location-precision/apply``: apply the current location
  preference to every existing observation (202, in the background);
* ``GET|PATCH /settings/notifications``: the in-app switch of every
  notification kind (opt-out);
* ``GET /account``; ``PATCH /account/profile`` (username, display name, bio,
  location label; moderated); ``PUT|DELETE /account/avatar``;
* ``POST /account/password``, ``POST /account/freeze``,
  ``POST /account/delete``: each needs the current password.

``POST /auth/reactivate`` lives on the auth router and
``PATCH /observations/{observation_id}`` on the observations router. Every
answer of this router carries ``Cache-Control: no-store``, problem documents
included. Writes are limited per user before any database or storage work
(``account-profile``, ``location-apply``, ``account-reauth`` plus the
account's login budget); 429 ``rate_limited`` with ``Retry-After``. The
object is mounted by ``app.api.router``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Final

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status
from fastapi.exceptions import RequestValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db, get_db_session
from app.core.limits import enforce_user_limit
from app.core.moderation import ContentModerationPipeline, get_moderation_pipeline
from app.core.no_store import NoStoreRoute
from app.events.publisher import schedule_relay
from app.modules.auth.dependencies import CurrentPrincipal, Principal, get_auth_toolkit
from app.modules.auth.schemas import TokenPair
from app.modules.auth.service import AccountProfile, AuthToolkit, TokenGrant
from app.modules.notifications.enums import NotificationKind
from app.modules.settings import account, privacy
from app.modules.settings import service as settings_service
from app.modules.settings.schemas import (
    AccountOut,
    AvatarUpdate,
    LocationApplyOut,
    NotificationPreferenceOut,
    NotificationPreferencesOut,
    NotificationPreferencesUpdate,
    PasswordChange,
    PasswordChangedOut,
    PasswordConfirmation,
    ProfileUpdate,
    SettingsOut,
    SettingsUpdate,
)

PROFILE_LIMITER: Final = "account-profile"
LOCATION_APPLY_LIMITER: Final = "location-apply"
# Every notification kind, in enum order (the switches the API lists).
NOTIFICATION_KINDS: Final = tuple(kind.value for kind in NotificationKind)

router = APIRouter(tags=["settings"], route_class=NoStoreRoute)

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
ToolkitDep = Annotated[AuthToolkit, Depends(get_auth_toolkit)]
PipelineDep = Annotated[ContentModerationPipeline, Depends(get_moderation_pipeline)]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _caller(principal: Principal) -> account.Caller:
    return account.Caller(
        user_id=principal.user_id, jti=principal.jti, expires_at=principal.expires_at
    )


def _settings_out(view: settings_service.UserSettingsView) -> SettingsOut:
    return SettingsOut.model_validate(view)


def _account_out(profile: AccountProfile) -> AccountOut:
    return AccountOut(
        id=profile.id,
        email=profile.email,
        role=profile.role,
        status=profile.status,
        username=profile.username,
        display_name=profile.display_name,
        bio=profile.bio,
        location_label=profile.location_label,
        avatar_url=profile.avatar_url,
        specialties=list(profile.specialties),
        created_at=profile.created_at,
    )


def _preferences_out(items: Sequence[tuple[str, bool]]) -> NotificationPreferencesOut:
    return NotificationPreferencesOut(
        channels=list(settings_service.NOTIFICATION_CHANNELS),
        items=[NotificationPreferenceOut(kind=kind, in_app=enabled) for kind, enabled in items],
    )


def _check_length(value: str | None, max_chars: int, field: str) -> None:
    """422 (request validation) for a text longer than the configured limit.

    The request model caps texts at their column width; the settings may
    only tighten that limit, which is checked here with the same error shape.
    """
    if value is not None and len(value) > max_chars:
        raise RequestValidationError(
            [
                {
                    "loc": ("body", field),
                    "msg": f"text must be at most {max_chars} characters",
                    "type": "string_too_long",
                }
            ]
        )


# --- Settings -----------------------------------------------------------------------------------


@router.get("/settings", summary="The caller's preferences")
async def read_settings(principal: CurrentPrincipal, session: SessionDep) -> SettingsOut:
    """Defaults until the first change."""
    async with session.begin():
        view = await settings_service.get_user_settings(session, principal.user_id)
    return _settings_out(view)


@router.patch("/settings", summary="Change the caller's preferences")
async def update_settings(
    body: SettingsUpdate,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
    background_tasks: BackgroundTasks,
) -> SettingsOut:
    """Every field is optional, none may be null, at least one is required.

    Moving ``profile_visibility`` away from ``private`` accepts every pending
    follow request. ``location_precision`` is the default of NEW observations
    (apply it to existing ones with ``POST /settings/location-precision/apply``).
    Errors: 422 ``empty_update``, 429 ``rate_limited``."""
    settings = _settings(request)
    await enforce_user_limit(PROFILE_LIMITER, settings.account.profile_limit, principal.user_id)
    changes = {name: getattr(body, name) for name in body.model_fields_set}
    if not changes:
        raise settings_service.EmptyUpdateError
    updated = await privacy.update_settings(session, principal.user_id, changes)
    if updated.accepted_requests:
        schedule_relay(background_tasks, settings)
    return _settings_out(updated.settings)


@router.post(
    "/settings/location-precision/apply",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Apply the location preference to every existing observation",
)
async def apply_location_precision(
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
    background_tasks: BackgroundTasks,
) -> LocationApplyOut:
    """Re-generalises every live observation of the caller with the CURRENT
    ``location_precision`` in the background (sensitive species stay
    generalised). Errors: 429 ``rate_limited``."""
    settings = _settings(request)
    await enforce_user_limit(
        LOCATION_APPLY_LIMITER, settings.account.location_apply_limit, principal.user_id
    )
    await privacy.request_location_apply(session, principal.user_id, now=datetime.now(UTC))
    schedule_relay(background_tasks, settings)
    return LocationApplyOut(status="scheduled")


@router.get("/settings/notifications", summary="The caller's notification switches")
async def get_notification_preferences(
    principal: CurrentPrincipal, session: SessionDep
) -> NotificationPreferencesOut:
    """One item per notification kind; a kind is on unless the caller turned it off."""
    async with session.begin():
        items = await settings_service.notification_preference_items(
            session, principal.user_id, NOTIFICATION_KINDS
        )
    return _preferences_out(items)


@router.patch("/settings/notifications", summary="Switch notification kinds on or off")
async def update_notification_preferences(
    body: NotificationPreferencesUpdate,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
) -> NotificationPreferencesOut:
    """Answers the full list. Errors: 422 ``unknown_notification_kind``, 429 ``rate_limited``."""
    settings = _settings(request)
    await enforce_user_limit(PROFILE_LIMITER, settings.account.profile_limit, principal.user_id)
    items = await privacy.set_notification_preferences(
        session,
        principal.user_id,
        {item.kind: item.in_app for item in body.items},
        NOTIFICATION_KINDS,
    )
    return _preferences_out(items)


# --- Account ------------------------------------------------------------------------------------


@router.get("/account", summary="The caller's account and profile")
async def get_account(principal: CurrentPrincipal, session: SessionDep) -> AccountOut:
    return _account_out(await account.current_profile(session, principal.user_id))


@router.patch("/account/profile", summary="Change the caller's profile")
async def update_profile(
    body: ProfileUpdate,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
    pipeline: PipelineDep,
) -> AccountOut:
    """At least one field; ``display_name``, ``bio`` and ``location_label`` accept
    ``null`` to clear them. Changed texts pass content moderation. Errors: 409
    ``username_taken``, 422 ``empty_update`` / ``content_rejected``, 429
    ``rate_limited``, 503 ``moderation_unavailable``."""
    settings = _settings(request)
    await enforce_user_limit(PROFILE_LIMITER, settings.account.profile_limit, principal.user_id)
    fields = {name: getattr(body, name) for name in body.model_fields_set}
    if not fields:
        raise settings_service.EmptyUpdateError
    _check_length(fields.get("bio"), settings.account.bio_max_chars, "bio")
    _check_length(
        fields.get("location_label"), settings.account.location_label_max_chars, "location_label"
    )
    profile = await account.update_profile(
        session, pipeline=pipeline, user_id=principal.user_id, fields=fields
    )
    return _account_out(profile)


@router.put("/account/avatar", summary="Set the caller's avatar")
async def put_avatar(
    body: AvatarUpdate,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
    pipeline: PipelineDep,
) -> AccountOut:
    """``media_id`` is an upload of purpose ``avatar`` (``POST /media/uploads``, at
    most ``account.avatar_max_bytes``). Errors: 404 ``media_not_found``, 422
    ``upload_missing`` / ``upload_invalid`` / ``invalid_image`` /
    ``content_rejected``, 409 ``upload_changed``, 429 ``rate_limited``, 503
    ``moderation_unavailable``."""
    settings = _settings(request)
    await enforce_user_limit(PROFILE_LIMITER, settings.account.profile_limit, principal.user_id)
    profile = await account.replace_avatar(
        session,
        db.sessionmaker,
        pipeline=pipeline,
        settings=settings,
        user_id=principal.user_id,
        media_id=body.media_id,
    )
    return _account_out(profile)


@router.delete(
    "/account/avatar", status_code=status.HTTP_204_NO_CONTENT, summary="Remove the avatar"
)
async def delete_avatar(
    principal: CurrentPrincipal, session: SessionDep, request: Request
) -> Response:
    """Idempotent. Errors: 429 ``rate_limited``."""
    settings = _settings(request)
    await enforce_user_limit(PROFILE_LIMITER, settings.account.profile_limit, principal.user_id)
    await account.remove_avatar(session, db.sessionmaker, user_id=principal.user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _token_pair(grant: TokenGrant) -> TokenPair:
    return TokenPair(
        access_token=grant.access_token,
        expires_in=grant.expires_in,
        refresh_token=grant.refresh_token,
        refresh_expires_in=grant.refresh_expires_in,
    )


@router.post("/account/password", summary="Change the password (ends every other session)")
async def change_password(
    body: PasswordChange,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
    toolkit: ToolkitDep,
) -> PasswordChangedOut:
    """Answers a new session for the caller; every other session ends.

    Errors: 403 ``invalid_password``, 422 ``password_unchanged`` /
    ``weak_password``, 429 ``rate_limited``."""
    grant = await account.change_password(
        session,
        settings=_settings(request),
        toolkit=toolkit,
        caller=_caller(principal),
        current_password=body.current_password,
        new_password=body.new_password,
    )
    return PasswordChangedOut(tokens=_token_pair(grant))


@router.post(
    "/account/freeze",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Freeze the account (reactivate with POST /auth/reactivate)",
)
async def freeze_account(
    body: PasswordConfirmation,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
    toolkit: ToolkitDep,
) -> Response:
    """Every session ends; the account is hidden everywhere until it is reactivated.

    Errors: 403 ``invalid_password``, 429 ``rate_limited``."""
    await account.freeze_account(
        session,
        settings=_settings(request),
        toolkit=toolkit,
        caller=_caller(principal),
        password=body.password,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/account/delete", status_code=status.HTTP_204_NO_CONTENT, summary="Delete the account"
)
async def delete_account(
    body: PasswordConfirmation,
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    request: Request,
    toolkit: ToolkitDep,
    background_tasks: BackgroundTasks,
) -> Response:
    """The account is gone at once (login impossible, every token rejected, the
    username free again); its data is erased in the background (decision D48).

    Errors: 403 ``invalid_password``, 429 ``rate_limited``."""
    settings = _settings(request)
    recorded = await account.delete_account(
        session,
        settings=settings,
        toolkit=toolkit,
        caller=_caller(principal),
        password=body.password,
    )
    if recorded:
        schedule_relay(background_tasks, settings)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
