"""Response bodies of the notifications API (``/notifications``)."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import AwareDatetime

from app.core.schemas import PublicSchema
from app.modules.auth.schemas import PublicUserOut
from app.modules.badges.schemas import BadgeBriefOut
from app.modules.notifications.enums import NotificationKind
from app.modules.observations.schemas import ObservationSpeciesOut


class ContestRefOut(PublicSchema):
    """A contest a notification names (never a draft)."""

    slug: str
    title: str


class AnnouncementRefOut(PublicSchema):
    """An announcement a notification names (published and not expired)."""

    id: uuid.UUID
    title: str


class NotificationRefsOut(PublicSchema):
    """The items a notification's payload names, rendered when the list is read.

    Each member is ``null`` when the payload names no such item, or when the
    item is gone or not visible to the caller (a retired species, a draft
    contest, an unpublished or expired announcement). Payloads themselves hold
    ids only.
    """

    species: ObservationSpeciesOut | None
    badge: BadgeBriefOut | None
    contest: ContestRefOut | None
    announcement: AnnouncementRefOut | None


class NotificationOut(PublicSchema):
    """An in-app notification of the caller.

    ``kind`` selects the client template; ``payload`` holds its variables
    (content ids and codes, see the notifications consumer). ``actor`` is the
    user who caused a social notification, rendered now (``null`` without an
    actor, or for an actor that is no longer active). ``refs`` renders the
    species, badge, contest and announcement the payload names. ``read_at`` is
    ``null`` while unread.
    """

    id: uuid.UUID
    kind: NotificationKind
    payload: dict[str, Any]
    actor: PublicUserOut | None
    refs: NotificationRefsOut
    created_at: AwareDatetime
    read_at: AwareDatetime | None


class UnreadCountOut(PublicSchema):
    """How many of the caller's notifications are unread."""

    count: int
