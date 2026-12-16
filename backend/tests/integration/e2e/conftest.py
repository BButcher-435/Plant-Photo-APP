"""Fixtures of the end-to-end scenarios.

``api_settings`` uses cheap Argon2 parameters (accounts register and log in
through the API; the production parameters cost ~60-90 ms per hash) and
keeps relay kicks off: scenarios 1-4 run the relay themselves through
``background``, scenario 5 turns kicks on for its real worker.

``anemone`` is the scenario's species, created by the curators' service
path (there is no encyclopedia write API in Phase 2). ``background``
(:class:`tests.integration.e2e.helpers.Background`) relays the outbox to the
test vhost and hands the verify tasks the broker delivers to the
verification consumer; the ``verification`` queue is emptied around each
test. ``deps`` are the verification adapters of the test settings (the
deterministic mock classifier and external reference). ``platform``
bundles all of it with the API client and the committed test session.
"""

# Turkish place names: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF002

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.observations.verification.pipeline import VerificationDeps
from app.modules.species.service import SpeciesBrief
from tests.factories.species import create_anemone_coronaria
from tests.integration.conftest import UploadToPresigned
from tests.integration.e2e.helpers import VERIFICATION_QUEUE, Background, Platform
from tests.integration.events.helpers import purged_queue

FAST_ARGON2: Final[dict[str, Any]] = {
    "argon2_time_cost": 1,
    "argon2_memory_cost_kib": 8 * 1024,
    "argon2_parallelism": 1,
}


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    return api_settings.model_copy(
        update={"security": api_settings.security.model_copy(update=FAST_ARGON2)}
    )


@pytest.fixture
async def anemone(session: AsyncSession) -> SpeciesBrief:
    """*Anemone coronaria* ("Anemon lalesi"): endemic to Manisa in the scenario (location
    sensitive), habitat Spil Dağı and the Manisa plain, active February-May,
    ``external_refs = {"gbif_key": 3033830}``."""
    return await create_anemone_coronaria(session)


@pytest.fixture
def background(app: FastAPI, api_settings: Settings, test_broker_url: str) -> Iterator[Background]:
    """The relay and the verification queue of the test vhost (emptied around the test)."""
    with purged_queue(test_broker_url, VERIFICATION_QUEUE) as connection:
        yield Background(api_settings, connection)


@pytest.fixture
def deps(api_settings: Settings) -> VerificationDeps:
    """The verification adapters and built-in rules of the test settings."""
    return VerificationDeps.create(api_settings)


@pytest.fixture
def platform(  # noqa: PLR0917 - one bundle instead of seven fixtures per test
    client: httpx.AsyncClient,
    session: AsyncSession,
    background: Background,
    deps: VerificationDeps,
    api_settings: Settings,
    anemone: SpeciesBrief,
    upload_to_presigned: UploadToPresigned,
) -> Platform:
    return Platform(
        client=client,
        session=session,
        background=background,
        deps=deps,
        settings=api_settings,
        anemone=anemone,
        upload_to_presigned=upload_to_presigned,
    )
