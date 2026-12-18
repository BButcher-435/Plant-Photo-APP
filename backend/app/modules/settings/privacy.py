"""Request flows of the privacy settings endpoints (``/settings``; sections 9.2, 9.6, 15.6).

Part of the API layer: the router calls these flows, which own their
transactions as a router does.

* :func:`update_settings` (``PATCH /settings``): one transaction takes the
  ``users`` row lock first (lock order users -> user_settings, so it
  serialises with account deletion), writes the changed preferences and,
  when the profile leaves ``private``, accepts every pending follow request
  (``social.accept_pending_requests``: exact counters, one
  ``follow.accepted`` per request). No event otherwise: every consumer of
  these switches reads them per request.
* :func:`set_notification_preferences` (``PATCH /settings/notifications``):
  read-modify-write of the stored opt-outs under the same locks.
* :func:`request_location_apply` (``POST /settings/location-precision/apply``):
  records ``user.location_preference_applied``; the ``observation_privacy``
  consumer applies the CURRENT preference to every existing observation
  (decision D50).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.events.events import UserLocationPreferenceApplied
from app.events.outbox import record_event
from app.modules.settings import service as settings_service
from app.modules.settings.account import lock_active_account
from app.modules.settings.enums import ProfileVisibility
from app.modules.social import service as social_service


@dataclass(frozen=True, slots=True)
class SettingsUpdated:
    """Result of :func:`update_settings`: the preferences now and the requests accepted."""

    settings: settings_service.UserSettingsView
    accepted_requests: int


async def update_settings(
    session: AsyncSession, user_id: uuid.UUID, changes: Mapping[str, object]
) -> SettingsUpdated:
    """``PATCH /settings`` in one transaction (module docstring); the caller kicks the
    relay when requests were accepted."""
    async with session.begin():
        await lock_active_account(session, user_id)
        before, after = await settings_service.update_user_settings(session, user_id, changes)
        accepted = 0
        if (
            before.profile_visibility is ProfileVisibility.PRIVATE
            and after.profile_visibility is not ProfileVisibility.PRIVATE
        ):
            accepted = await social_service.accept_pending_requests(session, user_id)
    return SettingsUpdated(settings=after, accepted_requests=accepted)


def check_kinds(items: Mapping[str, bool], kinds: Sequence[str]) -> None:
    """422 ``unknown_notification_kind`` for a kind that is not in ``kinds``."""
    if not set(items) <= set(kinds):
        raise settings_service.UnknownNotificationKindError


async def set_notification_preferences(
    session: AsyncSession, user_id: uuid.UUID, items: Mapping[str, bool], kinds: Sequence[str]
) -> list[tuple[str, bool]]:
    """``PATCH /settings/notifications``: store the switches and return every kind's state."""
    check_kinds(items, kinds)
    async with session.begin():
        await lock_active_account(session, user_id)
        await settings_service.set_notification_preferences(session, user_id, items)
        return await settings_service.notification_preference_items(session, user_id, kinds)


async def request_location_apply(
    session: AsyncSession, user_id: uuid.UUID, *, now: datetime
) -> None:
    """Record ``user.location_preference_applied`` (the caller kicks the relay)."""
    async with session.begin():
        record_event(session, UserLocationPreferenceApplied(user_id=user_id, requested_at=now))
