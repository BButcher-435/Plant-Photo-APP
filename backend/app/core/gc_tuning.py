"""Garbage collector thresholds of a serving process (``http.gc_thresholds``).

CPython's cyclic collector runs whenever container allocations outnumber
deallocations by the generation-0 threshold (700 by default), and every
tenth young collection also scans generation 1, every tenth of those the
whole heap. An API process keeps a large long-lived heap (the application,
its libraries, caches) and allocates thousands of objects per request, so
with the defaults it collects hundreds of times per second and each pass
over the older generations stops every request in flight. Higher thresholds
keep the same guarantees (cyclic garbage is still collected) with far fewer
passes: young objects mostly die by reference counting before a collection.

:func:`gc_thresholds` applies them for the lifetime of the application
(its lifespan) and restores the previous ones afterwards, so an application
started inside another process (the in-process test client) leaves that
process as it found it.
"""

from __future__ import annotations

import gc
from collections.abc import Iterator
from contextlib import contextmanager

import structlog

logger = structlog.get_logger(__name__)


@contextmanager
def gc_thresholds(thresholds: tuple[int, int, int] | None) -> Iterator[None]:
    """Set the collector's ``thresholds`` inside the block (``None``: leave them alone)."""
    if thresholds is None:
        yield
        return
    previous = gc.get_threshold()
    gc.set_threshold(*thresholds)
    logger.info("gc_thresholds_set", thresholds=list(thresholds), previous=list(previous))
    try:
        yield
    finally:
        gc.set_threshold(*previous)
