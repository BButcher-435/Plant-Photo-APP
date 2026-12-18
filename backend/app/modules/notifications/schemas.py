"""Response bodies of the notifications API (``/notifications``)."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import AwareDatetime

from app.core.schemas import PublicSchema
from app.modules.notifications.enums import NotificationKind


class NotificationOut(PublicSchema):
    """An in-app notification of the caller.

    ``kind`` selects the client template; ``payload`` holds its variables
    (ids and codes of the caller's own content, see the notifications
    consumer). ``read_at`` is ``null`` while unread.
    """

    id: uuid.UUID
    kind: NotificationKind
    payload: dict[str, Any]
    created_at: AwareDatetime
    read_at: AwareDatetime | None


class UnreadCountOut(PublicSchema):
    """How many of the caller's notifications are unread."""

    count: int
