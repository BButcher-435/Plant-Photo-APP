"""The seed's clock: the ANCHOR, anchor-relative dates and implied contest states.

The ANCHOR is the minute the anchor account (``ayse.yilmaz@example.org``) was
created, or the minute of the first run before it exists. Dates of the data
set that are a :class:`~datetime.timedelta` count from it, so every rerun
sees the same world; historical contests use absolute dates.

A contest whose dates count from the anchor moves on with the real time:
:func:`implied_contest_state` is the state its dates imply at ``now``, which
the seed's self-verification compares with the stored state after the
lifecycle ran (``scheduled`` before the start, ``active`` until the end,
``finished`` during the finalisation grace period, ``finalized`` after).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from app.seed.data import When

__all__ = ["ImpliedState", "anchor_of", "implied_contest_state", "resolve"]

ImpliedState = Literal["scheduled", "active", "finished", "finalized"]


def anchor_of(moment: datetime) -> datetime:
    """``moment`` in UTC truncated to the minute (the anchor's precision)."""
    if moment.tzinfo is None:
        msg = "the anchor needs an aware datetime"
        raise ValueError(msg)
    return moment.astimezone(UTC).replace(second=0, microsecond=0)


def resolve(when: When, *, anchor: datetime) -> datetime:
    """An absolute moment: ``when`` itself, or ``anchor + when`` for an offset."""
    if isinstance(when, timedelta):
        return anchor + when
    return when


def implied_contest_state(
    starts_at: datetime, ends_at: datetime, *, now: datetime, grace_hours: int
) -> ImpliedState:
    """The lifecycle state the dates imply at ``now`` (module docstring)."""
    if ends_at <= starts_at:
        msg = "a contest must end after it starts"
        raise ValueError(msg)
    if now < starts_at:
        return "scheduled"
    if now < ends_at:
        return "active"
    if now < ends_at + timedelta(hours=grace_hours):
        return "finished"
    return "finalized"
