"""Keyset pages whose rows are filtered after the query ("top-up rounds").

Some social lists skip rows the caller may not see (a follower that is no
longer active, a block-related requester, an observation post whose
observation became invisible). :func:`scan_page` reads keyset slices until a
page is full, the rows are exhausted or ``max_rounds`` slices were read. Its
next key is the key of the last item returned when the page is full, or of
the last row SCANNED when the rounds ran out first: a page may come back
short (even empty) with a cursor, and the client continues from it, so a long
run of invisible rows never costs one request an unbounded number of queries.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Generic, TypeVar

from app.core.pagination import CursorValue

R = TypeVar("R")

Key = tuple[CursorValue, ...]
Fetch = Callable[[Key | None, int], Awaitable[list[R]]]
Keep = Callable[[list[R]], Awaitable[list[R]]]


@dataclass(frozen=True, slots=True)
class ScanResult(Generic[R]):
    """The page's rows (at most ``limit``) and the key to continue after (``None``: end)."""

    items: list[R]
    next_key: Key | None


async def scan_page(
    *,
    after: Key | None,
    limit: int,
    max_rounds: int,
    fetch: Fetch[R],
    key: Callable[[R], Key],
    keep: Keep[R],
) -> ScanResult[R]:
    """A filtered keyset page (see the module docstring).

    ``fetch(after, count)`` returns at most ``count`` rows strictly after the
    key ``after`` in list order; ``keep(rows)`` returns the visible ones in
    the same order.
    """
    if limit < 1 or max_rounds < 1:
        msg = "limit and max_rounds must be >= 1"
        raise ValueError(msg)
    kept: list[R] = []
    position = after
    for _ in range(max_rounds):
        need = limit + 1 - len(kept)
        rows = await fetch(position, need)
        kept.extend(await keep(rows))
        if len(kept) > limit:
            page = kept[:limit]
            return ScanResult(items=page, next_key=key(page[-1]))
        if len(rows) < need:
            return ScanResult(items=kept, next_key=None)
        position = key(rows[-1])
    return ScanResult(items=kept, next_key=position)


def keys_of(values: Sequence[CursorValue]) -> Key:
    """A cursor's decoded values as a key tuple."""
    return tuple(values)
