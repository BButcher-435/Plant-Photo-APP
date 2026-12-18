"""Help endpoints (contract 9.8): guide and verification rules, languages, caching, limits."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.modules.observations.enums import ObservationStatus, RejectionReason
from app.modules.settings.help import REQUIRED_GUIDE_SECTIONS
from tests.integration.moderation.helpers import API, ActorFactory, problem

READS_PER_WINDOW = 6


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    """A small public read budget, so the limit is reachable."""
    return api_settings.model_copy(
        update={
            "map": api_settings.map.model_copy(update={"requests_per_window": READS_PER_WINDOW})
        }
    )


async def _get(client: httpx.AsyncClient, path: str, **params: Any) -> dict[str, Any]:
    response = await client.get(f"{API}{path}", params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_the_guide_defaults_to_turkish(
    client: httpx.AsyncClient, api_settings: Settings
) -> None:
    response = await client.get(f"{API}/help/guide")

    assert response.status_code == 200
    assert response.headers["cache-control"] == (
        f"public, max-age={api_settings.support.help_cache_seconds}"
    )
    guide = response.json()
    assert guide["lang"] == "tr"
    assert [section["id"] for section in guide["sections"]] == list(REQUIRED_GUIDE_SECTIONS)
    assert guide["sections"][0]["title"] == "Circuif'e hoş geldin"


async def test_the_guide_in_english(client: httpx.AsyncClient) -> None:
    guide = await _get(client, "/help/guide", lang="en")

    assert guide["lang"] == "en"
    assert guide["sections"][0]["title"] == "Welcome to Circuif"


async def test_an_unknown_language_is_rejected(client: httpx.AsyncClient) -> None:
    for path in ("/help/guide", "/help/verification-rules"):
        response = await client.get(f"{API}{path}", params={"lang": "de"})
        assert problem(response) == (422, "request_validation_failed")


async def test_the_verification_rules(client: httpx.AsyncClient, api_settings: Settings) -> None:
    rules = await _get(client, "/help/verification-rules")
    english = await _get(client, "/help/verification-rules", lang="en")

    assert rules["lang"] == "tr"
    assert [rule["name"] for rule in rules["rules"]] == [
        "content_moderation",
        "duplicate_check",
        "visual_recognition",
        "habitat_match",
        "location_consistency",
        "external_reference",
    ]
    weights = {rule["name"]: rule["weight"] for rule in rules["rules"]}
    assert weights == {
        "content_moderation": None,
        "duplicate_check": None,
        "location_consistency": None,
        **api_settings.verification.weights,
    }
    assert rules["thresholds"] == {
        "auto_verify_threshold": api_settings.verification.auto_verify_threshold,
        "min_prediction_confidence": api_settings.verification.min_prediction_confidence,
        "habitat_max_distance_km": api_settings.verification.habitat_max_distance_km,
    }
    assert {outcome["status"] for outcome in rules["outcomes"]} == {
        status.value for status in ObservationStatus
    }
    assert {reason["code"] for reason in rules["rejection_reasons"]} == {
        reason.value for reason in RejectionReason
    }
    privacy = rules["location_privacy"]
    assert (privacy["sensitive_cell_resolution"], privacy["generalized_cell_resolution"]) == (
        api_settings.geo.sensitive_h3_resolution,
        api_settings.geo.generalized_h3_resolution,
    )
    assert rules["rules"][0]["title"] != english["rules"][0]["title"]
    document = str(rules)
    assert "duplicate_phash" not in document and "gbif" not in document


async def test_signed_in_callers_read_the_same_help(
    client: httpx.AsyncClient, actors: ActorFactory
) -> None:
    user = await actors()

    response = await client.get(f"{API}/help/guide", headers=user.headers)

    assert response.status_code == 200
    assert response.json()["lang"] == "tr"


async def test_help_reads_share_the_public_read_limit(client: httpx.AsyncClient) -> None:
    for _ in range(READS_PER_WINDOW):
        assert (await client.get(f"{API}/help/guide")).status_code == 200

    response = await client.get(f"{API}/help/verification-rules")

    assert problem(response) == (429, "rate_limited")
    assert int(response.headers["retry-after"]) > 0
