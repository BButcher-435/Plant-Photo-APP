"""Fixtures of the latency and load tests.

``world`` seeds the data set of :mod:`tests.integration.perf.seed` with
``viewer_count`` viewers (one by default; the load test overrides it). The
seed analyses the tables it fills (realistic plans during the measurement);
``ANALYZE`` of a table emptied afterwards keeps those column statistics, so no
test may rely on the statistics other tests left behind (each session's
migration rebuild drops them all).
``api_settings`` raises the shared public read limit: a perf test sends
thousands of requests from one client (or one account) per minute, far above
the 120 per minute every client gets; ``test_rate_limit.py`` keeps the default
and asserts the 429. The celebrity threshold is the seed's
(:func:`~tests.integration.perf.seed.celebrity_threshold` of ``viewer_count``),
so exactly one followed author is pulled at read time like a real celebrity.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from tests.integration.perf.seed import PerfWorld, celebrity_threshold, seed_world

# Far above the requests a perf test sends per window (the limit is not under test there).
PERF_REQUESTS_PER_WINDOW = 1_000_000


@pytest.fixture
def viewer_count() -> int:
    return 1


@pytest.fixture
def api_settings(api_settings: Settings, viewer_count: int) -> Settings:
    return api_settings.model_copy(
        update={
            "map": api_settings.map.model_copy(
                update={"requests_per_window": PERF_REQUESTS_PER_WINDOW}
            ),
            "feed": api_settings.feed.model_copy(
                update={
                    "celebrity_follower_threshold": celebrity_threshold(viewer_count),
                    "requests_per_window": PERF_REQUESTS_PER_WINDOW,
                }
            ),
        }
    )


@pytest.fixture
async def world(session: AsyncSession, viewer_count: int) -> PerfWorld:
    return await seed_world(session, viewers=viewer_count)
