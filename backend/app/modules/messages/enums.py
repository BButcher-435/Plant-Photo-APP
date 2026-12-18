"""Enumerations of the messages module."""

from __future__ import annotations

from enum import StrEnum


class MessageKind(StrEnum):
    """Rendering hint of a message; ``observation_card`` embeds an observation."""

    TEXT = "text"
    IMAGE = "image"
    OBSERVATION_CARD = "observation_card"


class SyncEventKind(StrEnum):
    """What a per-user sync log entry is about (``dm_sync_events.kind``)."""

    MESSAGE = "message"
    READ = "read"
    CONVERSATION = "conversation"
