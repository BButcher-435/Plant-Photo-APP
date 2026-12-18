"""Request text fields whose schema constraint is their effective limit (contract 16.2; D86).

A client that generates its validation from ``openapi.json`` must get the
rules the server enforces. So a request text field declares its limits as
Pydantic constraints (``max_length``, ``min_length``, ``pattern``) and is
normalised in a ``mode="before"`` validator (:func:`normalised`): the
constraints apply to the normalised text the server stores, and the
document shows exactly them. Where a limit is also a setting, the setting's
default equals the schema constant and its validator caps it there (settings
may only tighten).

The normalisers themselves (:mod:`app.core.text`, the module's own) still
reject control characters and bidirectional overrides and check the
length; raw input longer than :data:`INPUT_FACTOR` times the limit is
refused before any normalisation work.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

__all__ = ["INPUT_FACTOR", "normalised"]

# Raw input bound in multiples of the limit: an oversized text costs no work.
INPUT_FACTOR: Final = 4


def normalised(value: object, normalize: Callable[[str], str | None], *, max_length: int) -> object:
    """``normalize(value)`` for a text; any other value unchanged (type validation
    rejects it). A text longer than ``INPUT_FACTOR * max_length`` is a
    :class:`ValueError` without being normalised."""
    if not isinstance(value, str):
        return value
    if len(value) > INPUT_FACTOR * max_length:
        msg = f"must be at most {max_length} characters"
        raise ValueError(msg)
    return normalize(value)
