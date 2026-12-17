"""Capturing what a module logs, independent of the global structlog configuration.

``structlog.testing.capture_logs()`` swaps the global processors, which a
module-level logger no longer sees once ``configure_logging`` ran (it caches
loggers on first use, and the app lifespan, the CLI and the worker all call
it), so its result would depend on which tests ran before.
:func:`capture_module_logs` replaces the module's ``logger`` for the block
instead. Entries look like ``capture_logs`` ones: the event, its key-value
pairs and ``log_level``; every level is recorded.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import ModuleType
from typing import Any

import structlog


@contextmanager
def capture_module_logs(module: ModuleType) -> Iterator[list[Any]]:
    """Record every event ``module.logger`` emits inside the block."""
    capture = structlog.testing.LogCapture()
    original = module.logger
    module.logger = structlog.wrap_logger(
        None, processors=[capture], wrapper_class=structlog.BoundLogger
    )
    try:
        yield capture.entries
    finally:
        module.logger = original
