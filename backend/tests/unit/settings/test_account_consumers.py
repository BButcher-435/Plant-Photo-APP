"""The ``account`` and ``observation_privacy`` consumers: wiring, budgets, error classes.

Their behaviour against PostgreSQL and Redis is covered by
``tests/integration/settings/test_account_deletion.py`` and
``tests/integration/settings/test_location_apply.py``.
"""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.events.consumer import PermanentEventError
from app.events.events import ObservationRejected, UserDeleted, UserLocationPreferenceApplied
from app.events.subscriptions import SUBSCRIPTIONS, Subscription
from app.modules.observations import consumers as privacy
from app.modules.settings import consumers as account
from app.workers.runtime import SOFT_LIMIT_MARGIN_SECONDS, RetryRequested
from tests.factories.events import envelope

ACCOUNT_SUBSCRIPTION = Subscription(account.ACCOUNT_CONSUMER, "circuif.default.account_erasure")
PRIVACY_SUBSCRIPTION = Subscription(
    privacy.OBSERVATION_PRIVACY_CONSUMER, "circuif.default.observation_privacy"
)


def _subscribed(subscription: Subscription) -> set[str]:
    return {event_type for event_type, entries in SUBSCRIPTIONS.items() if subscription in entries}


def _failing_factory() -> Any:
    raise OperationalError("SELECT 1", {}, ConnectionRefusedError("database down"))


def _account_deps(settings: Settings) -> account.AccountDeps:
    return account.AccountDeps(
        session_factory=cast(Any, _failing_factory),
        settings=settings,
        feed_store=cast(Any, None),
        redis=cast(Any, None),
        budget_seconds=None,
    )


def _privacy_deps(settings: Settings) -> privacy.ObservationPrivacyDeps:
    return privacy.ObservationPrivacyDeps(
        session_factory=cast(Any, _failing_factory), settings=settings, budget_seconds=None
    )


def _deleted() -> UserDeleted:
    return UserDeleted(user_id=uuid.uuid4(), deleted_at=datetime.now(UTC))


def _applied() -> UserLocationPreferenceApplied:
    return UserLocationPreferenceApplied(user_id=uuid.uuid4(), requested_at=datetime.now(UTC))


def _rejected() -> ObservationRejected:
    return ObservationRejected(
        observation_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        rejection_reason="other",
        verification_method="automatic",
    )


def test_the_account_consumer_subscribes_to_exactly_its_handled_events() -> None:
    assert _subscribed(ACCOUNT_SUBSCRIPTION) == {"user.deleted"} == set(account.HANDLERS)
    assert ACCOUNT_SUBSCRIPTION.queue == "default"


def test_the_privacy_consumer_subscribes_to_exactly_its_handled_events() -> None:
    assert (
        _subscribed(PRIVACY_SUBSCRIPTION)
        == {"user.location_preference_applied"}
        == set(privacy.HANDLERS)
    )
    assert PRIVACY_SUBSCRIPTION.queue == "default"


def test_visibility_changes_reach_every_projection() -> None:
    consumers = {entry.consumer for entry in SUBSCRIPTIONS["observation.visibility_changed"]}

    assert consumers == {"feed", "agenda", "map", "contests"}


async def test_the_account_consumer_dead_letters_other_events(settings: Settings) -> None:
    with pytest.raises(PermanentEventError, match="does not handle"):
        await account.handle(envelope(_rejected()), deps=_account_deps(settings))
    with pytest.raises(PermanentEventError):
        await account.handle({"event_type": "user.deleted"}, deps=_account_deps(settings))


async def test_the_privacy_consumer_dead_letters_other_events(settings: Settings) -> None:
    with pytest.raises(PermanentEventError, match="does not handle"):
        await privacy.handle(envelope(_deleted()), deps=_privacy_deps(settings))
    with pytest.raises(PermanentEventError):
        await privacy.handle(
            {"event_type": "user.location_preference_applied"}, deps=_privacy_deps(settings)
        )


async def test_database_outages_are_retried(settings: Settings) -> None:
    with pytest.raises(RetryRequested) as erasure_retry:
        await account.handle(envelope(_deleted()), deps=_account_deps(settings))
    with pytest.raises(RetryRequested) as privacy_retry:
        await privacy.handle(envelope(_applied()), deps=_privacy_deps(settings))

    for retry in (erasure_retry, privacy_retry):
        assert retry.value.countdown == settings.outbox.retry_base_seconds
        assert retry.value.reason == "OperationalError: transient infrastructure error"


async def test_programming_errors_are_not_retried(settings: Settings) -> None:
    def broken() -> Any:
        msg = "a defect"
        raise KeyError(msg)

    deps = account.AccountDeps(
        session_factory=cast(Any, broken),
        settings=settings,
        feed_store=cast(Any, None),
        redis=cast(Any, None),
        budget_seconds=None,
    )

    with pytest.raises(KeyError):
        await account.handle(envelope(_deleted()), deps=deps)


def test_an_unbounded_run_has_no_deadline() -> None:
    assert account.erasure_deadline(None, started=5.0) == math.inf


def test_the_deadline_leaves_the_margin_before_the_budget_ends() -> None:
    margin = account.DEADLINE_MARGIN_SECONDS

    assert account.erasure_deadline(100.0, started=50.0) == 50.0 + 100.0 - margin
    # A budget smaller than twice the margin keeps half of it usable.
    assert account.erasure_deadline(margin, started=0.0) == margin / 2


def test_the_lock_outlives_the_run(settings: Settings) -> None:
    margin = account.LOCK_TTL_MARGIN_SECONDS

    assert account.lock_ttl_seconds(60.0, settings) == 60.0 + margin
    assert (
        account.lock_ttl_seconds(None, settings) == settings.broker.task_time_limit_seconds + margin
    )


def test_the_run_budget_follows_the_soft_time_limit(settings: Settings) -> None:
    soft = float(settings.broker.task_soft_time_limit_seconds)
    expected = (
        soft - SOFT_LIMIT_MARGIN_SECONDS if soft > 2 * SOFT_LIMIT_MARGIN_SECONDS else soft / 2
    )

    assert privacy.run_budget_seconds(settings) == expected


def test_a_short_soft_limit_keeps_half_of_it(settings: Settings) -> None:
    short = settings.model_copy(
        update={
            "broker": settings.broker.model_copy(
                update={"task_soft_time_limit_seconds": int(SOFT_LIMIT_MARGIN_SECONDS)}
            )
        }
    )

    assert privacy.run_budget_seconds(short) == SOFT_LIMIT_MARGIN_SECONDS / 2
