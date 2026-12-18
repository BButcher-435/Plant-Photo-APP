"""The Manisa "Anemon lalesi" end-to-end scenarios 1-4 (design contract section 12).

Everything a person does goes through the HTTP API: registering and logging
in, finding the species, requesting an upload, POSTing the JPEG (with EXIF
GPS) to the presigned S3 form, submitting the observation, reading it as the
observer, as another user and anonymously, deleting it, and the expert's
queue -> detail -> decision. The background work runs as in production, only
on demand: the real outbox relay publishes the verify task to the broker's
test vhost, and the envelope the broker delivers is handed to the
verification consumer (:class:`tests.integration.e2e.helpers.Background`).
Scenario 5 (``test_full_stack.py``) replaces that with a real worker.

Privacy (FOG-6, KVKK) is asserted on every response, envelope, event payload
and log row: none may reveal the raw point, the GPS altitude, EXIF or an
original upload (:func:`tests.privacy.assert_no_raw_location`).

Each scenario is one test; its phases are helper functions that read like
the steps of the story.
"""

# Turkish text: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001, RUF003

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, Final

import h3
import pytest
from geoalchemy2.shape import to_shape

from app.cli import EXIT_OK, change_specialty, grant_role
from app.core.enums import LocationVisibility, UserRole
from app.core.storage import Bucket
from app.events.enums import OutboxStatus
from app.events.publisher import dispatch_task_id
from app.modules.observations.enums import (
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationMethod,
    VerificationStep,
)
from app.modules.observations.verification.classifier import ClassifierUnavailableError
from app.modules.observations.verification.pipeline import (
    VERIFICATION_CONSUMER,
    HandlingResult,
    VerificationDeps,
    retry_countdown,
)
from app.modules.observations.verification.rules import Prediction
from app.workers.runtime import RetryRequested
from tests.factories.media import image_bytes, reencoded
from tests.factories.verification import (
    ScriptedClassifier,
    is_processed,
    load_observation,
    verification_logs,
)
from tests.integration.e2e.helpers import (
    ALL_PASSED,
    ANKARA,
    API,
    RULES,
    SENSITIVE_RESOLUTION,
    SPIL,
    Delivery,
    MobileUser,
    Platform,
    anemone_body,
    assert_logs_private,
    assert_metadata_free_webp,
    derivative_buckets,
    derivative_keys,
    fetch,
    generalised_location,
    is_presigned_private_url,
    is_public_url,
    only_in,
    outbox_rows,
    photo_at,
    stored_exif,
    trail,
)
from tests.integration.observations.helpers import raw_point

# The duplicated photo of scenario 2 (EXIF GPS at Spil Dağı).
DUPLICATED_SEED: Final = 202
DUPLICATED_PHOTO: Final = image_bytes(
    DUPLICATED_SEED, gps=(SPIL.latitude, SPIL.longitude, SPIL.altitude_m)
)


# --- Scenario 1: the happy path --------------------------------------------------------------


async def _find_species(platform: Platform) -> None:
    """The encyclopedia (public, no login) finds the species and hides its polygon."""
    anemone, client = platform.anemone, platform.client
    found = await client.get(f"{API}/species", params={"q": "anemon lalesi"})
    assert found.status_code == 200, found.text
    (summary,) = [item for item in found.json()["items"] if item["id"] == str(anemone.id)]
    assert summary["common_name_tr"] == "Anemon lalesi"
    assert summary["is_location_sensitive"] is True
    assert summary["has_habitat_range"] is True
    detail = await client.get(f"{API}/species/{anemone.id}")
    species = detail.json()
    assert species["endemic_region"] == "Manisa (Spil Dağı)"
    assert species["active_months"] == [2, 3, 4, 5]
    assert species["external_refs"] == {"gbif_key": 3033830}
    assert "POLYGON" not in detail.text.upper()


async def _submit_at_spil(
    platform: Platform, observer: MobileUser, stranger: MobileUser
) -> tuple[uuid.UUID, uuid.UUID, str]:
    """Upload + submit: 202 pending, generalised at once, invisible to others.

    Returns the observation id, the media id and the request id of the POST.
    """
    media_id = await observer.upload_photo(platform.upload_to_presigned, photo_at(101, SPIL))
    response = await observer.submit(anemone_body(media_id, platform.anemone, SPIL))
    assert response.status_code == 202, response.text
    accepted = response.json()
    observation_id = uuid.UUID(accepted["id"])
    assert response.headers["location"].endswith(f"{API}/observations/{observation_id}")
    assert accepted["status"] == "pending"
    assert accepted["species"] is None
    assert accepted["suggested_species"]["id"] == str(platform.anemone.id)
    assert accepted["user"] == {
        "id": str(observer.user_id),
        "username": observer.username,
        "display_name": "Doğa Gözlemcisi",
        "avatar_url": None,
    }
    assert accepted["media"] == {"thumb_url": None, "display_url": None}
    # Sensitive until verified (fail closed): already only the res-6 cell.
    assert accepted["location"] == generalised_location(SPIL)
    assert accepted["requested_location_visibility"] == "exact"
    SPIL.assert_not_in(accepted)
    for viewer in (stranger, None):
        assert (await platform.view(viewer, observation_id)).status_code == 404
    # Not processed yet: no derivative anywhere.
    assert await derivative_keys(platform.session, media_id) == {}
    return observation_id, media_id, response.headers["x-request-id"]


async def _relay_submission(
    platform: Platform, observation_id: uuid.UUID, media_id: uuid.UUID, request_id: str
) -> Delivery:
    """The real relay publishes exactly the verify task the event calls for."""
    (submitted,) = await outbox_rows(platform.session, observation_id)
    assert submitted.event_type == "observation.submitted"
    assert submitted.status is OutboxStatus.PENDING
    assert await platform.background.relay() == 1
    (delivery,) = await platform.background.take_deliveries(1)
    assert delivery.task_id == dispatch_task_id(submitted.id, VERIFICATION_CONSUMER)
    envelope = delivery.envelope
    assert envelope["event_id"] == str(submitted.id)
    assert envelope["event_type"] == "observation.submitted"
    # The request id travels with the event, and on to the decision's event.
    assert envelope["headers"]["correlation_id"] == request_id
    assert envelope["payload"] == {
        "observation_id": str(observation_id),
        "user_id": str(submitted.payload["user_id"]),
        "media_id": str(media_id),
    }
    SPIL.assert_not_in(envelope)
    return delivery


async def _assert_verified_views(
    platform: Platform, observer: MobileUser, stranger: MobileUser, observation_id: uuid.UUID
) -> dict[str, Any]:
    """Verified, species set, generalised and public; the same for everyone else."""
    verified: dict[str, Any] = (await observer.observation(observation_id)).json()
    assert verified["status"] == "verified"
    assert verified["species"]["id"] == str(platform.anemone.id)
    assert verified["species"]["scientific_name"] == "Anemone coronaria"
    assert verified["verification_method"] == "automatic"
    assert verified["verified_at"] is not None
    # 0.9 * 0.5 (mock classifier) + 1.0 * 0.3 (inside, April) + 1.0 * 0.2 (GBIF key).
    assert verified["confidence_score"] == pytest.approx(0.95)
    assert verified["location"] == generalised_location(SPIL)
    assert is_public_url(verified["media"]["thumb_url"])
    assert is_public_url(verified["media"]["display_url"])
    SPIL.assert_not_in(verified)
    for viewer in (stranger, None):
        seen = await platform.view(viewer, observation_id)
        assert seen.status_code == 200, seen.text
        body = seen.json()
        assert body["status"] == "verified"
        assert body["location"] == generalised_location(SPIL)
        assert body["media"] == verified["media"]
        assert body["requested_location_visibility"] is None
        SPIL.assert_not_in(body)
    listed = (await observer.mine()).json()
    assert [item["id"] for item in listed["items"]] == [str(observation_id)]
    SPIL.assert_not_in(listed)
    await assert_metadata_free_webp(verified["media"]["thumb_url"], longest_side=256)
    await assert_metadata_free_webp(verified["media"]["display_url"], longest_side=1280)
    return verified


async def _assert_verified_state(
    platform: Platform, observation_id: uuid.UUID, media_id: uuid.UUID, request_id: str
) -> None:
    """Server side: raw point kept, cell centre public, one log row per rule, events, claim."""
    session = platform.session
    observation = await load_observation(session, observation_id)
    assert observation.status is ObservationStatus.VERIFIED
    assert observation.species_id == platform.anemone.id
    assert observation.is_location_sensitive is True
    assert observation.location_visibility is LocationVisibility.GENERALIZED
    assert observation.grid_resolution == SENSITIVE_RESOLUTION
    assert raw_point(observation) == pytest.approx((SPIL.latitude, SPIL.longitude))
    assert observation.altitude_m == SPIL.altitude_m
    assert observation.public_location is not None
    public = to_shape(observation.public_location)
    cell = h3.latlng_to_cell(SPIL.latitude, SPIL.longitude, SENSITIVE_RESOLUTION)
    assert (public.y, public.x) == pytest.approx(h3.cell_to_latlng(cell))
    assert observation.public_altitude_m is None
    # The EXIF GPS went to the sensitive column only.
    exif = await stored_exif(session, media_id)
    assert exif is not None
    assert exif["gps"]["latitude"] == pytest.approx(SPIL.latitude, abs=1e-4)

    logs = await verification_logs(session, observation_id)
    assert trail(logs) == ALL_PASSED
    assert logs[-1].step is VerificationStep.AGGREGATE
    assert_logs_private(logs, SPIL)

    submitted, verified = await outbox_rows(session, observation_id)
    assert submitted.status is OutboxStatus.PUBLISHED
    assert verified.event_type == "observation.verified"
    assert verified.payload["species_id"] == str(platform.anemone.id)
    assert verified.payload["is_location_sensitive"] is True
    assert verified.payload["verification_method"] == "automatic"
    assert verified.headers == {"correlation_id": request_id, "causation_id": str(submitted.id)}
    SPIL.assert_not_in(verified.payload)
    assert await is_processed(session, submitted.id, VERIFICATION_CONSUMER)
    # observation.verified goes to the Phase 3 projection consumers (other queues):
    # published, and no verify task is sent.
    assert await platform.background.relay() == 1
    await platform.background.assert_no_delivery()
    assert {row.status for row in await outbox_rows(session, observation_id)} == {
        OutboxStatus.PUBLISHED
    }
    assert await derivative_buckets(session, media_id) == only_in(Bucket.PUBLIC)


async def _assert_redelivery_changes_nothing(
    platform: Platform,
    observer: MobileUser,
    delivery: Delivery,
    observation_id: uuid.UUID,
    media_id: uuid.UUID,
) -> None:
    """The same envelope again, and the same upload submitted again: no effect."""
    session = platform.session
    version = (await load_observation(session, observation_id)).version_id
    log_count = len(await verification_logs(session, observation_id))
    keys = await derivative_keys(session, media_id)
    assert await platform.background.verify(delivery, platform.deps) is (
        HandlingResult.ALREADY_HANDLED
    )
    assert (await load_observation(session, observation_id)).version_id == version
    assert len(await verification_logs(session, observation_id)) == log_count
    assert len(await outbox_rows(session, observation_id)) == 2
    assert await derivative_keys(session, media_id) == keys
    again = await observer.submit(anemone_body(media_id, platform.anemone, SPIL))
    assert again.status_code == 202, again.text
    assert again.json()["id"] == str(observation_id)
    assert len(await outbox_rows(session, observation_id)) == 2
    assert await platform.background.relay() == 0


async def _delete_and_assert_gone(
    platform: Platform,
    observer: MobileUser,
    stranger: MobileUser,
    observation_id: uuid.UUID,
    public_display_url: str,
) -> None:
    """DELETE: gone for everyone; the derivatives leave the public bucket."""
    session = platform.session
    media_id = (await load_observation(session, observation_id)).media_id
    assert (await observer.delete(observation_id)).status_code == 204
    assert await derivative_buckets(session, media_id) == only_in(Bucket.ORIGINALS)
    assert (await fetch(public_display_url)).status_code in {403, 404}
    for viewer in (observer, stranger, None):
        assert (await platform.view(viewer, observation_id)).status_code == 404
    assert (await observer.mine()).json()["items"] == []
    *_, deleted = await outbox_rows(session, observation_id)
    assert deleted.event_type == "observation.deleted"
    assert deleted.payload == {
        "observation_id": str(observation_id),
        "user_id": str(observer.user_id),
        "was_verified": True,
    }
    assert await platform.background.relay() == 1
    await platform.background.assert_no_delivery()


async def test_scenario_1_spil_dagi_anemone_is_verified_generalised_and_published(
    platform: Platform,
) -> None:
    observer = await platform.register("observer", display_name="Doğa Gözlemcisi")
    stranger = await platform.register("stranger")
    await _find_species(platform)

    observation_id, media_id, request_id = await _submit_at_spil(platform, observer, stranger)
    delivery = await _relay_submission(platform, observation_id, media_id, request_id)
    assert await platform.background.verify(delivery, platform.deps) is HandlingResult.VERIFIED

    verified = await _assert_verified_views(platform, observer, stranger, observation_id)
    await _assert_verified_state(platform, observation_id, media_id, request_id)
    await _assert_redelivery_changes_nothing(platform, observer, delivery, observation_id, media_id)
    await _delete_and_assert_gone(
        platform, observer, stranger, observation_id, verified["media"]["display_url"]
    )


# --- Scenario 2: the same photo again ---------------------------------------------------------


@pytest.mark.parametrize(
    ("copy", "kind"),
    [
        pytest.param(lambda: DUPLICATED_PHOTO, "exact", id="byte-identical"),
        pytest.param(lambda: reencoded(DUPLICATED_SEED), "near", id="re-encoded"),
    ],
)
async def test_scenario_2_the_same_photo_from_another_user_is_rejected_as_a_duplicate(
    platform: Platform, copy: Callable[[], bytes], kind: str
) -> None:
    session = platform.session
    first = await platform.register("first")
    second = await platform.register("second")
    first_id = await platform.submit_photo(first, DUPLICATED_PHOTO, SPIL)
    assert await platform.relay_and_verify() is HandlingResult.VERIFIED

    # The same photo, uploaded by somebody else: the very bytes, or re-encoded
    # (other bytes, no EXIF, a near duplicate by every perceptual signal).
    second_id = await platform.submit_photo(second, copy(), SPIL)
    assert await platform.relay_and_verify() is HandlingResult.REJECTED

    rejected = (await second.observation(second_id)).json()
    assert rejected["status"] == "rejected"
    assert rejected["rejection_reason"] == "duplicate"
    assert rejected["verification_method"] == "automatic"
    assert rejected["species"] is None
    assert is_presigned_private_url(rejected["media"]["display_url"])
    SPIL.assert_not_in(rejected)
    for viewer in (first, None):
        assert (await platform.view(viewer, second_id)).status_code == 404

    observation = await load_observation(session, second_id)
    assert observation.rejection_reason is RejectionReason.DUPLICATE
    assert observation.duplicate_of_id == first_id
    assert observation.species_id is None
    # Not verified: the location stays sensitive (fail closed).
    assert observation.is_location_sensitive is True
    assert observation.location_visibility is LocationVisibility.GENERALIZED

    logs = await verification_logs(session, second_id)
    assert trail(logs) == [
        (1, 0, "content_moderation", StepOutcome.PASSED),
        (1, 1, "duplicate_check", StepOutcome.FAILED),
        (1, 2, "aggregate", StepOutcome.FAILED),
    ]
    assert logs[1].details["duplicate_of_id"] == str(first_id)
    (match,) = logs[1].details["matches"]
    assert match["kind"] == kind
    assert match["observation_id"] == str(first_id)
    assert match["counted"] is True
    assert logs[-1].details["rejection_reason"] == "duplicate"
    assert_logs_private(logs, SPIL)

    submitted, rejection = await outbox_rows(session, second_id)
    assert submitted.status is OutboxStatus.PUBLISHED
    assert rejection.event_type == "observation.rejected"
    assert rejection.payload == {
        "observation_id": str(second_id),
        "user_id": str(second.user_id),
        "rejection_reason": "duplicate",
        "verification_method": "automatic",
    }
    assert await is_processed(session, submitted.id, VERIFICATION_CONSUMER)
    # A rejected photo never becomes public; the original stays verified and public.
    assert await derivative_buckets(session, observation.media_id) == only_in(Bucket.ORIGINALS)
    original = await platform.view(None, first_id)
    assert original.status_code == 200
    assert original.json()["status"] == "verified"


# --- Scenario 3: out of range, decided by an expert ---------------------------------------------


async def _make_flower_expert(platform: Platform, expert: MobileUser) -> None:
    """An administrator grants the role and the specialty (CLI); the old token dies."""
    settings = platform.settings
    assert await grant_role(settings, email=expert.email, role=UserRole.EXPERT) == EXIT_OK
    granted = await change_specialty(settings, email=expert.email, category="flower", grant=True)
    assert granted == EXIT_OK
    stale = await expert.me()
    assert stale.status_code == 401
    assert stale.json()["code"] == "token_revoked"
    await expert.login()
    account = (await expert.me()).json()
    assert account["role"] == "expert"
    assert account["specialties"] == ["flower"]


async def _open_queue(platform: Platform, expert: MobileUser, observation_id: uuid.UUID) -> None:
    """Call 1: the queue holds the observation, with its reasons and scores."""
    queue = await platform.client.get(f"{API}/review/queue", headers=expert.headers)
    assert queue.status_code == 200, queue.text
    (item,) = queue.json()["items"]
    assert item["observation_id"] == str(observation_id)
    assert item["reasons"] == ["low_confidence"]
    assert item["predicted_species"]["id"] == str(platform.anemone.id)
    assert item["predicted_confidence"] == pytest.approx(0.9)
    assert item["suggested_species"]["id"] == str(platform.anemone.id)
    # 0.9 * 0.5 + 0.0 * 0.3 (far outside the range) + 1.0 * 0.2.
    assert item["confidence_score"] == pytest.approx(0.65)
    assert item["is_location_sensitive"] is True
    assert is_presigned_private_url(item["thumb_url"])
    ANKARA.assert_not_in(queue.json())


async def _open_detail(
    platform: Platform, expert: MobileUser, observation_id: uuid.UUID
) -> dict[str, Any]:
    """Call 2: the decision screen shows only the res-6 region of the location."""
    detail = await platform.client.get(
        f"{API}/review/observations/{observation_id}", headers=expert.headers
    )
    assert detail.status_code == 200, detail.text
    screen: dict[str, Any] = detail.json()
    cell = h3.latlng_to_cell(ANKARA.latitude, ANKARA.longitude, SENSITIVE_RESOLUTION)
    centre_latitude, centre_longitude = h3.cell_to_latlng(cell)
    assert screen["location"] == {
        "region": {
            "h3": cell,
            "resolution": SENSITIVE_RESOLUTION,
            "center": {
                "latitude": pytest.approx(centre_latitude),
                "longitude": pytest.approx(centre_longitude),
            },
        },
        "public": None,
    }
    assert screen["status"] == "expert_review"
    assert [item["species"]["id"] for item in screen["predictions"]] == [str(platform.anemone.id)]
    assert screen["habitat"]["inside"] is False
    assert screen["habitat"]["outcome"] == "failed"
    max_distance_km = platform.settings.verification.habitat_max_distance_km
    assert screen["habitat"]["distance_km"] > max_distance_km
    assert screen["external_reference"]["matched"] is True
    assert [(entry["attempt"], entry["seq"], entry["rule_name"]) for entry in screen["trail"]] == [
        (attempt, seq, name) for attempt, seq, name, _ in ALL_PASSED
    ]
    assert is_presigned_private_url(screen["display_url"])
    await assert_metadata_free_webp(screen["display_url"], longest_side=1280)
    ANKARA.assert_not_in(screen)
    return screen


async def _approve(
    platform: Platform, expert: MobileUser, observation_id: uuid.UUID, version_id: int
) -> str:
    """Call 3: approve; returns the decision's request id."""
    decision = await platform.client.post(
        f"{API}/review/observations/{observation_id}/decision",
        headers=expert.headers,
        json={
            "action": "approve",
            "version_id": version_id,
            "comment": "Tür doğru; Ankara kaydı istisnai.",
        },
    )
    assert decision.status_code == 200, decision.text
    decided = decision.json()
    assert decided["status"] == "verified"
    assert decided["verification_method"] == "expert"
    assert decided["species"]["id"] == str(platform.anemone.id)
    assert decided["is_location_sensitive"] is True
    assert decided["version_id"] > version_id
    ANKARA.assert_not_in(decided)
    request_id: str = decision.headers["x-request-id"]
    return request_id


async def _assert_expert_verified(
    platform: Platform,
    observer: MobileUser,
    expert: MobileUser,
    observation_id: uuid.UUID,
    decision_request_id: str,
) -> None:
    """Verified by the expert for everyone, generalised, photo public, events recorded."""
    session = platform.session
    final = (await observer.observation(observation_id)).json()
    assert final["status"] == "verified"
    assert final["verification_method"] == "expert"
    assert final["location"] == generalised_location(ANKARA)
    assert is_public_url(final["media"]["display_url"])
    ANKARA.assert_not_in(final)
    public = await platform.view(None, observation_id)
    assert public.status_code == 200
    ANKARA.assert_not_in(public.json())

    observation = await load_observation(session, observation_id)
    assert observation.verification_method is VerificationMethod.EXPERT
    assert observation.verified_by_id == expert.user_id
    assert observation.location_visibility is LocationVisibility.GENERALIZED
    assert observation.grid_resolution == SENSITIVE_RESOLUTION
    assert await derivative_buckets(session, observation.media_id) == only_in(Bucket.PUBLIC)
    logs = await verification_logs(session, observation_id)
    decision = logs[-1]
    assert (decision.attempt, decision.seq) == (1, len(RULES) + 1)
    assert decision.step is VerificationStep.EXPERT_DECISION
    assert decision.actor_id == expert.user_id
    assert decision.outcome is StepOutcome.PASSED
    assert_logs_private(logs, ANKARA)

    submitted, review, verified = await outbox_rows(session, observation_id)
    assert submitted.status is OutboxStatus.PUBLISHED
    assert review.event_type == "observation.review_requested"
    assert review.payload["reasons"] == ["low_confidence"]
    assert review.payload["category_code"] == "flower"
    assert verified.event_type == "observation.verified"
    assert verified.payload["verification_method"] == "expert"
    assert verified.payload["species_id"] == str(platform.anemone.id)
    assert verified.headers["correlation_id"] == decision_request_id
    for row in (review, verified):
        ANKARA.assert_not_in(row.payload)
    assert await platform.background.relay() == 2
    await platform.background.assert_no_delivery()


async def test_scenario_3_anemone_near_ankara_is_approved_by_a_flower_expert_in_three_calls(
    platform: Platform,
) -> None:
    observer = await platform.register("observer")
    expert = await platform.register("expert")
    observation_id = await platform.submit_photo(observer, photo_at(303, ANKARA), ANKARA)
    assert await platform.relay_and_verify() is HandlingResult.EXPERT_REVIEW

    waiting = (await observer.observation(observation_id)).json()
    assert waiting["status"] == "expert_review"
    assert waiting["species"] is None
    assert is_presigned_private_url(waiting["media"]["display_url"])
    ANKARA.assert_not_in(waiting)
    assert (await platform.view(expert, observation_id)).status_code == 404
    media_id = (await load_observation(platform.session, observation_id)).media_id
    assert await derivative_buckets(platform.session, media_id) == only_in(Bucket.ORIGINALS)

    await _make_flower_expert(platform, expert)
    await _open_queue(platform, expert, observation_id)
    screen = await _open_detail(platform, expert, observation_id)
    request_id = await _approve(platform, expert, observation_id, screen["version_id"])
    await _assert_expert_verified(platform, observer, expert, observation_id, request_id)


# --- Scenario 4: FOG-4, the classifier is down ----------------------------------------------------


async def _assert_waiting_for_retry(
    platform: Platform, observer: MobileUser, observation_id: uuid.UUID, reason: str
) -> None:
    """Recorded and pending; the ERROR row and the processed (private) photo exist."""
    session = platform.session
    waiting = (await observer.observation(observation_id)).json()
    assert waiting["status"] == "pending"
    assert waiting["species"] is None
    assert is_presigned_private_url(waiting["media"]["display_url"])
    SPIL.assert_not_in(waiting)
    observation = await load_observation(session, observation_id)
    assert observation.status is ObservationStatus.PENDING
    assert observation.verification_attempts == 1
    assert observation.last_verification_error == reason
    logs = await verification_logs(session, observation_id)
    assert trail(logs) == [
        (1, 0, "content_moderation", StepOutcome.PASSED),
        (1, 1, "duplicate_check", StepOutcome.PASSED),
        (1, 2, "visual_recognition", StepOutcome.ERROR),
        (1, 3, "aggregate", StepOutcome.ERROR),
    ]
    assert logs[2].explanation == reason
    assert logs[2].details == {"error_type": "ClassifierUnavailableError", "on_error": "retry"}
    assert logs[-1].details["decision"] == "retry"
    (submitted,) = await outbox_rows(session, observation_id)
    assert submitted.status is OutboxStatus.PUBLISHED
    assert not await is_processed(session, submitted.id, VERIFICATION_CONSUMER)
    assert await derivative_buckets(session, observation.media_id) == only_in(Bucket.ORIGINALS)


async def test_scenario_4_an_unavailable_classifier_loses_nothing_and_the_retry_verifies(
    platform: Platform,
) -> None:
    session = platform.session
    observer = await platform.register("observer")
    observation_id = await platform.submit_photo(observer, photo_at(404, SPIL), SPIL)
    classifier = ScriptedClassifier(
        ClassifierUnavailableError("the classifier service is down"),
        [Prediction(platform.anemone.id, None, 0.9)],
    )
    deps = VerificationDeps.create(platform.settings, classifier=classifier)
    (delivery,) = await platform.background.relay_verify_tasks(1)

    # Attempt 1: the classifier is unavailable -> a retry with backoff is requested.
    with pytest.raises(RetryRequested) as retry:
        await platform.background.verify(delivery, deps)
    settings = platform.settings.verification
    assert retry.value.countdown == retry_countdown(
        1, base_seconds=settings.retry_base_seconds, max_seconds=settings.retry_max_seconds
    )
    assert retry.value.reason == "ClassifierUnavailableError: the classifier service is down"
    await _assert_waiting_for_retry(platform, observer, observation_id, retry.value.reason)

    # Attempt 2 (Celery retries the task with the same envelope): the classifier is back.
    assert await platform.background.verify(delivery, deps) is HandlingResult.VERIFIED
    assert classifier.calls == 2
    verified = (await observer.observation(observation_id)).json()
    assert verified["status"] == "verified"
    assert verified["species"]["id"] == str(platform.anemone.id)
    assert verified["location"] == generalised_location(SPIL)
    assert is_public_url(verified["media"]["display_url"])
    SPIL.assert_not_in(verified)
    observation = await load_observation(session, observation_id)
    assert observation.verification_attempts == 2
    logs = await verification_logs(session, observation_id)
    assert trail(logs)[4:] == [(2, seq, name, outcome) for _, seq, name, outcome in ALL_PASSED]
    assert_logs_private(logs, SPIL)
    submitted, verified_event = await outbox_rows(session, observation_id)
    assert verified_event.event_type == "observation.verified"
    assert await is_processed(session, submitted.id, VERIFICATION_CONSUMER)
    assert await derivative_buckets(session, observation.media_id) == only_in(Bucket.PUBLIC)
