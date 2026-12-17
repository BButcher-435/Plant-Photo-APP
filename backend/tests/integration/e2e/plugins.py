"""Adapter plugins for the full-stack scenarios, loaded by a real worker by import path.

:class:`FlakyClassifier` (``verification.classifier =
"tests.integration.e2e.plugins:FlakyClassifier"``) is unavailable on its
first call and afterwards answers like the mock classifier: the user's
suggested species with ``verification.mock_classifier_confidence``. Whether
the first call happened is kept in a marker file named by the
:data:`STATE_FILE_ENV` environment variable, so it holds across worker
processes and task deliveries (FOG-4: the retry finds the classifier back).
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Final

import anyio

from app.core.config import Settings
from app.modules.observations.verification.classifier import ClassifierUnavailableError
from app.modules.observations.verification.rules import MediaFacts, Prediction

STATE_FILE_ENV: Final = "E2E_FLAKY_CLASSIFIER_STATE"
UNAVAILABLE_MESSAGE: Final = "the classifier service is restarting"


class FlakyClassifier:
    """Unavailable once (per marker file), then echoes the suggested species."""

    name = "flaky"
    version = "1"

    def __init__(self, *, state_file: Path, confidence: float) -> None:
        self._state_file = anyio.Path(state_file)
        self._confidence = confidence

    @classmethod
    def from_settings(cls, settings: Settings) -> FlakyClassifier:
        return cls(
            state_file=Path(os.environ[STATE_FILE_ENV]),
            confidence=settings.verification.mock_classifier_confidence,
        )

    async def predict(
        self,
        media: MediaFacts,
        *,
        category_code: str | None,
        suggested_species_id: uuid.UUID | None,
        top_k: int,
    ) -> list[Prediction]:
        if not await self._state_file.exists():
            await self._state_file.write_text("unavailable once\n")
            raise ClassifierUnavailableError(UNAVAILABLE_MESSAGE)
        if suggested_species_id is None:
            return []
        return [Prediction(suggested_species_id, None, self._confidence)]
