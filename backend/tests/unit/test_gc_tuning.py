"""``app.core.gc_tuning.gc_thresholds``: the collector's thresholds while an application
serves, restored afterwards (the in-process test client shares its process)."""

from __future__ import annotations

import gc
from collections.abc import Iterator

import pytest

from app.core.gc_tuning import gc_thresholds


@pytest.fixture(autouse=True)
def known_thresholds() -> Iterator[tuple[int, int, int]]:
    original = gc.get_threshold()
    gc.set_threshold(700, 10, 10)
    yield (700, 10, 10)
    gc.set_threshold(*original)


def test_the_thresholds_hold_inside_the_block_only() -> None:
    with gc_thresholds((10_000, 20, 20)):
        assert gc.get_threshold() == (10_000, 20, 20)
        assert gc.isenabled()

    assert gc.get_threshold() == (700, 10, 10)


def test_the_previous_thresholds_return_after_an_error() -> None:
    with pytest.raises(RuntimeError), gc_thresholds((5_000, 15, 15)):
        raise RuntimeError

    assert gc.get_threshold() == (700, 10, 10)


def test_none_leaves_the_thresholds_alone() -> None:
    gc.set_threshold(1_234, 5, 6)
    with gc_thresholds(None):
        assert gc.get_threshold() == (1_234, 5, 6)

    assert gc.get_threshold() == (1_234, 5, 6)
