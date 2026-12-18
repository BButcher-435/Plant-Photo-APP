"""Settings module public interface (read-only until Phase 4).

Other modules read a user's preferences only through these functions. A user
without a ``user_settings`` row (registration does not create one) has the
model defaults; the settings endpoints that write the row arrive in Phase 4.

* :func:`get_location_precision`: default location visibility of new
  observations;
* :func:`privacy_preferences` -> :class:`PrivacyPreferences`: profile
  visibility, leaderboard and journal exposure (profile privacy rules of the
  social module, leaderboards, public journals);
* :func:`restricted_profile_ids`: the users among many whose profile is not
  public (feed ranking);
* :func:`notification_enabled`: whether a notification kind may be delivered
  on a channel.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LocationVisibility
from app.core.orm import uuid_array_param
from app.modules.settings.enums import ProfileVisibility
from app.modules.settings.models import UserSettings

# Default exposure of new observations: the ``user_settings.location_precision``
# column default (a unit test keeps the two equal).
DEFAULT_LOCATION_PRECISION: Final = LocationVisibility.EXACT
# The in-app notification channel (the notifications table).
IN_APP_CHANNEL: Final = "in_app"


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


# The model defaults (a unit test keeps them equal to the column defaults).
DEFAULT_PRIVACY: Final = PrivacyPreferences(
    profile_visibility=ProfileVisibility.PUBLIC,
    show_in_leaderboards=True,
    show_journal_publicly=True,
)


# Built once: every feed page asks for the privacy of its authors.
_PRIVACY_PREFERENCES: Final = sa.select(
    UserSettings.user_id,
    UserSettings.profile_visibility,
    UserSettings.show_in_leaderboards,
    UserSettings.show_journal_publicly,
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
