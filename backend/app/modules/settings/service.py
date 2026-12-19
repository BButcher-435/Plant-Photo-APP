"""Settings module public interface.

Other modules read a user's preferences only through these functions. A user
without a ``user_settings`` row (registration does not create one) has the
model defaults; the first write creates the row (``INSERT ... ON CONFLICT DO
NOTHING``, then the row is locked and updated).

Reading:

* :func:`get_location_precision`: default location visibility of new
  observations;
* :func:`privacy_preferences` -> :class:`PrivacyPreferences`: profile
  visibility, leaderboard and journal exposure, who may message the user
  (profile privacy rules of the social module, leaderboards, public journals,
  the direct-message policy);
* :func:`restricted_profile_ids`: the users among many whose profile is not
  public (feed ranking);
* :func:`notification_enabled`: whether a notification kind may be delivered
  on a channel;
* :func:`get_user_settings` -> :class:`UserSettingsView` and
  :func:`notification_preference_items` (``GET /settings``,
  ``GET /settings/notifications``).

Writing (``PATCH /settings``, ``PATCH /settings/notifications``, account
deletion): :func:`update_user_settings`, :func:`set_notification_preferences`
and :func:`delete_user_settings`. They never commit; the caller locks the
``users`` row first (lock order users -> user_settings).

Notification preferences are stored canonically: a disabled kind is
``{kind: {"in_app": false}}`` and enabling a kind removes its key, so the
stored document only lists opt-outs (opt-out semantics, one channel: D52).
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

import sqlalchemy as sa
import structlog
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LocationVisibility
from app.core.errors import ValidationError
from app.core.orm import uuid_array_param
from app.modules.settings.enums import MessagePermission, ProfileVisibility, ThemePreference
from app.modules.settings.models import UserSettings

# Default exposure of new observations: the ``user_settings.location_precision``
# column default (a unit test keeps the two equal).
DEFAULT_LOCATION_PRECISION: Final = LocationVisibility.EXACT
# The in-app notification channel (the notifications table).
IN_APP_CHANNEL: Final = "in_app"
# The channels a notification preference can switch (only in-app exists: D52).
NOTIFICATION_CHANNELS: Final = (IN_APP_CHANNEL,)
# Interface languages (``user_settings.language``).
SUPPORTED_LANGUAGES: Final = ("tr", "en")

logger = structlog.get_logger(__name__)


class EmptyUpdateError(ValidationError):
    default_code = "empty_update"
    default_detail = "The request changes nothing: send at least one field."


class UnknownNotificationKindError(ValidationError):
    default_code = "unknown_notification_kind"
    default_detail = "The notification kind is not known."


async def get_location_precision(session: AsyncSession, user_id: uuid.UUID) -> LocationVisibility:
    """The user's default location visibility for new observations.

    The stored ``location_precision``, or :data:`DEFAULT_LOCATION_PRECISION`
    when the user has no settings row. Sensitive species are generalised
    whatever this says (``app.modules.observations.geo``).
    """
    stored = await session.scalar(
        sa.select(UserSettings.location_precision).where(UserSettings.user_id == user_id)
    )
    return LocationVisibility(stored) if stored is not None else DEFAULT_LOCATION_PRECISION


@dataclass(frozen=True, slots=True)
class PrivacyPreferences:
    """The privacy switches other modules apply to a user's content."""

    profile_visibility: ProfileVisibility
    show_in_leaderboards: bool
    show_journal_publicly: bool
    messages_from: MessagePermission


# The model defaults (a unit test keeps them equal to the column defaults).
DEFAULT_PRIVACY: Final = PrivacyPreferences(
    profile_visibility=ProfileVisibility.PUBLIC,
    show_in_leaderboards=True,
    show_journal_publicly=True,
    messages_from=MessagePermission.FOLLOWERS,
)


# Built once: every feed page asks for the privacy of its authors.
_PRIVACY_PREFERENCES: Final = sa.select(
    UserSettings.user_id,
    UserSettings.profile_visibility,
    UserSettings.show_in_leaderboards,
    UserSettings.show_journal_publicly,
    UserSettings.messages_from,
).where(UserSettings.user_id == sa.any_(uuid_array_param("user_ids")))


async def privacy_preferences(
    session: AsyncSession, user_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, PrivacyPreferences]:
    """:class:`PrivacyPreferences` for every id in ``user_ids``.

    Users without a settings row (and unknown ids) get :data:`DEFAULT_PRIVACY`.
    """
    wanted = set(user_ids)
    if not wanted:
        return {}
    rows = await session.execute(_PRIVACY_PREFERENCES, {"user_ids": list(wanted)})
    stored = {
        row.user_id: PrivacyPreferences(
            profile_visibility=ProfileVisibility(row.profile_visibility),
            show_in_leaderboards=row.show_in_leaderboards,
            show_journal_publicly=row.show_journal_publicly,
            messages_from=MessagePermission(row.messages_from),
        )
        for row in rows
    }
    return {user_id: stored.get(user_id, DEFAULT_PRIVACY) for user_id in wanted}


_RESTRICTED_PROFILE_IDS: Final = sa.select(UserSettings.user_id).where(
    UserSettings.user_id == sa.any_(uuid_array_param("user_ids")),
    UserSettings.profile_visibility != ProfileVisibility.PUBLIC,
)


async def restricted_profile_ids(
    session: AsyncSession, user_ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """The ids among ``user_ids`` whose profile is NOT public (``followers`` or
    ``private``). Users without a settings row have the default public profile.

    The same decision as ``privacy_preferences(...)[id].profile_visibility``,
    answered with the (usually few) restricted rows only.
    """
    wanted = list(set(user_ids))
    if not wanted:
        return set()
    return set(await session.scalars(_RESTRICTED_PROFILE_IDS, {"user_ids": wanted}))


def preference_allows(
    preferences: Mapping[str, Any], kind: str, channel: str = IN_APP_CHANNEL
) -> bool:
    """Whether ``notification_preferences`` allow ``kind`` on ``channel``.

    Opt-out semantics: only an explicit ``False`` disables, either for the
    whole kind (``{"badge_awarded": false}``) or for one channel
    (``{"badge_awarded": {"in_app": false}}``). Anything else (missing keys,
    other values) leaves the notification enabled.
    """
    setting = preferences.get(kind)
    if setting is False:
        return False
    return not (isinstance(setting, Mapping) and setting.get(channel) is False)


async def notification_enabled(
    session: AsyncSession, user_id: uuid.UUID, kind: str, channel: str = IN_APP_CHANNEL
) -> bool:
    """Whether the user accepts notifications of ``kind`` on ``channel``
    (:func:`preference_allows` over the stored preferences; no row: enabled)."""
    stored = await session.scalar(
        sa.select(UserSettings.notification_preferences).where(UserSettings.user_id == user_id)
    )
    if not isinstance(stored, Mapping):
        return True
    return preference_allows(stored, kind, channel)


async def users_accepting(
    session: AsyncSession, user_ids: Iterable[uuid.UUID], kind: str, channel: str = IN_APP_CHANNEL
) -> set[uuid.UUID]:
    """The users among ``user_ids`` who accept ``kind`` on ``channel``
    (:func:`notification_enabled` for many users in one query; no row: enabled)."""
    wanted = list(set(user_ids))
    if not wanted:
        return set()
    rows = await session.execute(
        sa.select(UserSettings.user_id, UserSettings.notification_preferences).where(
            UserSettings.user_id == sa.any_(uuid_array_param("user_ids"))
        ),
        {"user_ids": wanted},
    )
    refusing = {
        row.user_id
        for row in rows
        if isinstance(row.notification_preferences, Mapping)
        and not preference_allows(row.notification_preferences, kind, channel)
    }
    return set(wanted) - refusing


# --- Settings view and writes (Phase 4) -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UserSettingsView:
    """Every preference of ``GET /settings`` (the model defaults without a row)."""

    profile_visibility: ProfileVisibility
    location_precision: LocationVisibility
    messages_from: MessagePermission
    show_in_leaderboards: bool
    show_journal_publicly: bool
    language: str
    theme: ThemePreference


# The model defaults (a unit test keeps them equal to the column defaults).
DEFAULT_SETTINGS: Final = UserSettingsView(
    profile_visibility=DEFAULT_PRIVACY.profile_visibility,
    location_precision=DEFAULT_LOCATION_PRECISION,
    messages_from=DEFAULT_PRIVACY.messages_from,
    show_in_leaderboards=DEFAULT_PRIVACY.show_in_leaderboards,
    show_journal_publicly=DEFAULT_PRIVACY.show_journal_publicly,
    language="tr",
    theme=ThemePreference.SYSTEM,
)
# The columns of :class:`UserSettingsView` (also the fields ``PATCH /settings`` accepts).
SETTINGS_FIELDS: Final = (
    "profile_visibility",
    "location_precision",
    "messages_from",
    "show_in_leaderboards",
    "show_journal_publicly",
    "language",
    "theme",
)


def _view(row: UserSettings) -> UserSettingsView:
    return UserSettingsView(
        profile_visibility=ProfileVisibility(row.profile_visibility),
        location_precision=LocationVisibility(row.location_precision),
        messages_from=MessagePermission(row.messages_from),
        show_in_leaderboards=row.show_in_leaderboards,
        show_journal_publicly=row.show_journal_publicly,
        language=row.language,
        theme=ThemePreference(row.theme),
    )


async def get_user_settings(session: AsyncSession, user_id: uuid.UUID) -> UserSettingsView:
    """The user's preferences; :data:`DEFAULT_SETTINGS` without a row."""
    row = await session.scalar(sa.select(UserSettings).where(UserSettings.user_id == user_id))
    return _view(row) if row is not None else DEFAULT_SETTINGS


async def _locked_row(session: AsyncSession, user_id: uuid.UUID) -> UserSettings:
    """The user's settings row, created when missing, locked ``FOR UPDATE``."""
    await session.execute(
        pg_insert(UserSettings)
        .values(user_id=user_id)
        .on_conflict_do_nothing(index_elements=[UserSettings.user_id])
    )
    row: UserSettings = (
        await session.scalars(
            sa.select(UserSettings)
            .where(UserSettings.user_id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).one()
    return row


async def update_user_settings(
    session: AsyncSession, user_id: uuid.UUID, changes: Mapping[str, object]
) -> tuple[UserSettingsView, UserSettingsView]:
    """Write the given preferences; returns ``(before, after)``.

    ``INSERT ... ON CONFLICT DO NOTHING``, then ``SELECT ... FOR UPDATE``,
    then an UPDATE of the columns whose value changes (none: no UPDATE).
    ``changes`` maps :data:`SETTINGS_FIELDS` names to valid values; the
    caller validated them (``language`` in :data:`SUPPORTED_LANGUAGES`).
    """
    unknown = set(changes) - set(SETTINGS_FIELDS)
    if unknown:
        msg = f"not settings fields: {sorted(unknown)}"
        raise ValueError(msg)
    if "language" in changes and changes["language"] not in SUPPORTED_LANGUAGES:
        msg = "unsupported language"
        raise ValueError(msg)
    row = await _locked_row(session, user_id)
    before = _view(row)
    changed: dict[str, Any] = {
        name: value for name, value in changes.items() if getattr(before, name) != value
    }
    if changed:
        await session.execute(
            sa.update(UserSettings)
            .where(UserSettings.user_id == user_id)
            .values(**changed, updated_at=sa.func.now())
            .execution_options(synchronize_session=False)
        )
        logger.info("user_settings_updated", user_id=str(user_id), fields=sorted(changed))
    return before, dataclasses.replace(before, **changed)


def _canonical_preferences(stored: Mapping[str, Any], items: Mapping[str, bool]) -> dict[str, Any]:
    """``stored`` with ``items`` applied in canonical form (disabled = ``{"in_app": false}``)."""
    result = {kind: value for kind, value in stored.items() if kind not in items}
    for kind, enabled in items.items():
        if not enabled:
            result[kind] = {IN_APP_CHANNEL: False}
    return result


async def notification_preference_items(
    session: AsyncSession, user_id: uuid.UUID, kinds: Sequence[str]
) -> list[tuple[str, bool]]:
    """``(kind, in_app enabled)`` for every kind of ``kinds``, in that order."""
    stored = await session.scalar(
        sa.select(UserSettings.notification_preferences).where(UserSettings.user_id == user_id)
    )
    preferences: Mapping[str, Any] = stored if isinstance(stored, Mapping) else {}
    return [(kind, preference_allows(preferences, kind)) for kind in kinds]


async def set_notification_preferences(
    session: AsyncSession, user_id: uuid.UUID, items: Mapping[str, bool]
) -> None:
    """Switch the in-app channel of the given kinds (read-modify-write under the row lock).

    The caller checked that every kind exists. Canonical storage: a disabled
    kind is ``{kind: {"in_app": false}}``; enabling removes the key.
    """
    if not items:
        return
    row = await _locked_row(session, user_id)
    current = row.notification_preferences
    stored: Mapping[str, Any] = current if isinstance(current, Mapping) else {}
    updated = _canonical_preferences(stored, items)
    if updated != stored:
        await session.execute(
            sa.update(UserSettings)
            .where(UserSettings.user_id == user_id)
            .values(notification_preferences=updated, updated_at=sa.func.now())
            .execution_options(synchronize_session=False)
        )


async def delete_user_settings(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Delete the user's settings row (account deletion, transaction 1); no row is fine."""
    await session.execute(
        sa.delete(UserSettings)
        .where(UserSettings.user_id == user_id)
        .execution_options(synchronize_session=False)
    )
