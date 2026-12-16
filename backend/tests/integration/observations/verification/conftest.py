"""Fixtures of the verification integration tests.

The pipeline runs in the test's event loop on the process-wide ``db``,
``redis_manager`` and ``object_storage`` that ``worker_resources``
initialises (``await handle_observation_submitted(envelope, deps=...)``), and
the committed ``session`` arranges data and reads results. ``api_settings``
uses cheap Argon2 parameters (accounts are created with them) and
``verification_overrides`` (``VerificationSettings`` fields; parametrise it
to change one)::

    @pytest.mark.parametrize("verification_overrides", [{"max_attempts": 2}])

``deps`` are the built-in rules over the mock adapters with these settings;
tests that need other adapters build their own with ``make_deps``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.auth.models import User
from app.modules.observations.verification.pipeline import VerificationDeps
from app.modules.species.service import SpeciesBrief
from tests.factories.auth import create_user
from tests.factories.species import create_anemone_coronaria, create_species
from tests.factories.verification import Submission, create_submission

_FAST_ARGON2: Final[dict[str, Any]] = {
    "argon2_time_cost": 1,
    "argon2_memory_cost_kib": 8 * 1024,
    "argon2_parallelism": 1,
}


@pytest.fixture
def verification_overrides() -> dict[str, Any]:
    """``VerificationSettings`` fields to change for one test (parametrise to set)."""
    return {}


@pytest.fixture
def api_settings(api_settings: Settings, verification_overrides: dict[str, Any]) -> Settings:
    return api_settings.model_copy(
        update={
            "security": api_settings.security.model_copy(update=_FAST_ARGON2),
            "verification": api_settings.verification.model_validate(
                {**api_settings.verification.model_dump(), **verification_overrides}
            ),
        }
    )


MakeDeps = Callable[..., VerificationDeps]


@pytest.fixture
def make_deps(worker_resources: Settings) -> MakeDeps:
    """``VerificationDeps.create`` with the test settings (overrides as keywords)."""

    def make(**overrides: Any) -> VerificationDeps:
        settings = overrides.pop("settings", worker_resources)
        return VerificationDeps.create(settings, **overrides)

    return make


@pytest.fixture
def deps(make_deps: MakeDeps) -> VerificationDeps:
    return make_deps()


@pytest.fixture
async def author(session: AsyncSession, api_settings: Settings) -> User:
    return await create_user(session, settings=api_settings.security)


@pytest.fixture
async def other_author(session: AsyncSession, api_settings: Settings) -> User:
    return await create_user(session, settings=api_settings.security)


@pytest.fixture
async def anemone(session: AsyncSession) -> SpeciesBrief:
    """Anemone coronaria: endemic (location sensitive), Manisa range, months 2..5."""
    return await create_anemone_coronaria(session)


@pytest.fixture
async def common_species(session: AsyncSession) -> SpeciesBrief:
    """A widespread, not location sensitive flower with the same Manisa range."""
    return await create_species(
        session,
        scientific_name="Papaver rhoeas",
        common_name_tr="Gelincik",
        habitat_wkt="MULTIPOLYGON(((27.20 38.45, 27.80 38.45, 27.80 38.80, 27.20 38.80, "
        "27.20 38.45)))",
        external_refs={"gbif_key": 3189405},
    )


@pytest.fixture
async def submission(
    session: AsyncSession, worker_resources: Settings, author: User, anemone: SpeciesBrief
) -> Submission:
    """A submitted Anemone coronaria observation of ``author`` on Spil Dagi in April."""
    return await create_submission(
        session, user_id=author.id, suggested=anemone, settings=worker_resources
    )
