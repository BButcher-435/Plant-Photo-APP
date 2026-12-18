"""Phase 4 settings: social, moderation, messages, account, support, observations, media GC."""

from __future__ import annotations

import math
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import (
    AccountSettings,
    FeedSettings,
    ImageLabelThreshold,
    MediaSettings,
    MessagesSettings,
    ModerationSettings,
    ObservationSettings,
    RateLimitRule,
    Settings,
    SocialSettings,
    SupportSettings,
)
from app.core.moderation import ContentSurface


def _settings(**values: Any) -> Settings:
    # Never read a developer's .env file from inside the test-suite.
    return Settings(_env_file=None, **values)


def _rule(limit: int, window_seconds: int) -> RateLimitRule:
    return RateLimitRule(limit=limit, window_seconds=window_seconds)


# --- RateLimitRule ---------------------------------------------------------------


def test_rate_limit_rules_are_frozen_and_strict() -> None:
    rule = _rule(3, 60)

    with pytest.raises(ValidationError):
        rule.limit = 4  # type: ignore[misc]
    with pytest.raises(ValidationError, match="extra"):
        RateLimitRule.model_validate({"limit": 1, "window_seconds": 1, "burst": 2})
    for bad in ({"limit": 0, "window_seconds": 1}, {"limit": 1, "window_seconds": 0}):
        with pytest.raises(ValidationError):
            RateLimitRule.model_validate(bad)


# --- Defaults ---------------------------------------------------------------------


def test_social_defaults_match_the_contract() -> None:
    social = _settings().social

    assert social.max_post_photos == 4
    assert social.post_body_max_chars == 5000
    assert social.comment_max_chars == 2000
    assert (social.page_size_default, social.page_size_max) == (20, 50)
    assert social.list_max_rounds == 4
    assert social.max_blocks_per_user == 5000
    assert social.post_limit == _rule(30, 3600)
    assert social.edit_limit == _rule(60, 3600)
    assert social.comment_limit == _rule(120, 3600)
    assert social.reaction_limit == _rule(600, 3600)
    assert social.follow_limit == _rule(200, 3600)
    assert social.block_limit == _rule(100, 3600)
    assert social.report_limit == _rule(20, 3600)


def test_moderation_defaults_match_the_contract() -> None:
    moderation = _settings().moderation

    assert moderation.text_rules == [
        "blocked_terms",
        "link_limit",
        "coordinate_disclosure",
        "reserved_names",
    ]
    assert moderation.image_rules == ["image_labels"]
    assert moderation.image_adapter == "none"
    assert moderation.image_thresholds == {
        "nsfw": ImageLabelThreshold(review=0.6, reject=0.9),
        "violence": ImageLabelThreshold(review=0.7, reject=0.95),
    }
    assert moderation.blocked_terms_path is None
    assert moderation.blocked_terms_extra == []
    assert moderation.max_links == {
        "post": 2,
        "comment": 1,
        "message": 3,
        "profile": 1,
        "identity": 0,
        "observation_note": 1,
    }
    assert set(moderation.max_links) == {surface.value for surface in ContentSurface}
    assert moderation.blocked_link_domains == []
    assert moderation.coordinate_min_decimals == 4
    assert moderation.mock_image_labels == {}


def test_messages_defaults_match_the_contract() -> None:
    messages = _settings().messages

    assert messages.body_max_chars == 4000
    assert messages.send_limit == _rule(30, 60)
    assert messages.daily_send_limit == _rule(1000, 86_400)
    assert messages.new_conversation_limit == _rule(30, 86_400)
    assert messages.open_attempt_limit == _rule(120, 3600)
    assert messages.state_limit == _rule(300, 60)
    assert messages.sync_limit == _rule(120, 60)
    assert messages.ws_connect_limit == _rule(30, 60)
    assert messages.ws_ip_connect_limit == _rule(120, 60)
    assert messages.sync_retention_days == 30
    assert messages.sync_purge_batch_size == 500
    assert messages.ws_auth_timeout_seconds == 5.0
    assert messages.ws_heartbeat_seconds == 25.0
    assert messages.ws_idle_timeout_seconds == 75.0
    assert messages.ws_ack_timeout_seconds == 30.0
    assert messages.ws_send_timeout_seconds == 10.0
    assert messages.ws_safety_poll_seconds == 60.0
    assert messages.ws_max_unacked_frames == 4
    assert messages.ws_batch_size == 100
    assert messages.ws_max_frame_bytes == 8192
    assert messages.ws_frames_per_minute == 120
    assert messages.ws_max_connections_per_user == 5
    assert messages.ws_max_connections_per_process == 5000
    assert messages.ws_fetch_concurrency == 8
    assert messages.hub_reconnect_max_seconds == 10.0


def test_account_support_observation_and_additions_match_the_contract() -> None:
    settings = _settings()

    account = settings.account
    assert account.reauth_limit == _rule(10, 900)
    assert account.profile_limit == _rule(30, 3600)
    assert account.location_apply_limit == _rule(3, 86_400)
    assert account.avatar_max_bytes == 5 * 1024 * 1024
    assert account.bio_max_chars == 500
    assert account.location_label_max_chars == 120
    assert account.privacy_batch_size == 200
    assert account.erasure_batch_size == 500
    assert account.erasure_settle_seconds == 60
    assert account.erasure_max_runs == 100
    assert account.erasure_sweep_grace_minutes == 30
    assert account.erasure_sweep_max_users == 20
    support = settings.support
    assert support.ticket_limit == _rule(5, 86_400)
    assert support.close_limit == _rule(30, 3600)
    assert support.max_open_tickets == 10
    assert support.help_cache_seconds == 3600
    assert settings.observations.write_limit == _rule(120, 3600)
    assert settings.feed.follow_backfill_limit == 50
    assert settings.media.gc_interval_seconds == 600
    assert settings.media.gc_batch_size == 200
    assert settings.media.orphan_grace_seconds == 86_400


def test_mutable_moderation_defaults_are_not_shared() -> None:
    first, second = ModerationSettings(), ModerationSettings()
    first.text_rules.append("acme.moderation:Spam")
    first.max_links["post"] = 9

    assert "acme.moderation:Spam" not in second.text_rules
    assert second.max_links["post"] == 2


def test_phase4_values_are_read_from_prefixed_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CIRCUIF_SOCIAL__POST_LIMIT__LIMIT", "1000000")
    monkeypatch.setenv("CIRCUIF_SOCIAL__POST_LIMIT__WINDOW_SECONDS", "60")
    monkeypatch.setenv("CIRCUIF_MODERATION__TEXT_RULES", '["acme.moderation:Spam"]')
    monkeypatch.setenv("CIRCUIF_MODERATION__IMAGE_ADAPTER", "mock")
    monkeypatch.setenv("CIRCUIF_MESSAGES__WS_HEARTBEAT_SECONDS", "1")
    monkeypatch.setenv("CIRCUIF_MESSAGES__WS_IDLE_TIMEOUT_SECONDS", "2")
    monkeypatch.setenv("CIRCUIF_MESSAGES__WS_SAFETY_POLL_SECONDS", "2")
    monkeypatch.setenv("CIRCUIF_ACCOUNT__ERASURE_SETTLE_SECONDS", "0")
    monkeypatch.setenv("CIRCUIF_SUPPORT__MAX_OPEN_TICKETS", "3")
    monkeypatch.setenv("CIRCUIF_OBSERVATIONS__WRITE_LIMIT__LIMIT", "7")
    monkeypatch.setenv("CIRCUIF_MEDIA__ORPHAN_GRACE_SECONDS", "3600")

    settings = _settings()

    assert settings.social.post_limit == _rule(1_000_000, 60)
    assert settings.moderation.text_rules == ["acme.moderation:Spam"]
    assert settings.moderation.image_adapter == "mock"
    assert settings.messages.ws_heartbeat_seconds == 1.0
    assert settings.messages.ws_idle_timeout_seconds == 2.0
    assert settings.account.erasure_settle_seconds == 0
    assert settings.support.max_open_tickets == 3
    assert settings.observations.write_limit == _rule(7, 3600)
    assert settings.media.orphan_grace_seconds == 3600


# --- Field bounds -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("model", "field", "low", "high"),
    [
        (SocialSettings, "max_post_photos", 1, 4),
        (SocialSettings, "post_body_max_chars", 1, 5000),
        (SocialSettings, "comment_max_chars", 1, 2000),
        (SocialSettings, "list_max_rounds", 1, 10),
        (SocialSettings, "max_blocks_per_user", 1, 100_000),
        (ModerationSettings, "coordinate_min_decimals", 2, 8),
        (MessagesSettings, "body_max_chars", 1, 4000),
        (MessagesSettings, "sync_retention_days", 1, 365),
        (MessagesSettings, "sync_purge_batch_size", 10, 5000),
        (MessagesSettings, "ws_max_unacked_frames", 1, 32),
        (MessagesSettings, "ws_batch_size", 1, 100),
        (MessagesSettings, "ws_max_frame_bytes", 512, 65_536),
        (MessagesSettings, "ws_max_connections_per_user", 1, 50),
        (MessagesSettings, "ws_fetch_concurrency", 1, 64),
        (AccountSettings, "bio_max_chars", 1, 500),
        (AccountSettings, "location_label_max_chars", 1, 120),
        (AccountSettings, "privacy_batch_size", 10, 2000),
        (AccountSettings, "erasure_batch_size", 50, 5000),
        (AccountSettings, "erasure_settle_seconds", 0, 3600),
        (AccountSettings, "erasure_max_runs", 1, 1000),
        (AccountSettings, "erasure_sweep_grace_minutes", 5, 1440),
        (AccountSettings, "erasure_sweep_max_users", 1, 500),
        (SupportSettings, "max_open_tickets", 1, 100),
        (SupportSettings, "help_cache_seconds", 60, 86_400),
        (FeedSettings, "follow_backfill_limit", 1, 500),
        (MediaSettings, "gc_interval_seconds", 60, 86_400),
        (MediaSettings, "gc_batch_size", 1, 2000),
        (MediaSettings, "orphan_grace_seconds", 3600, 604_800),
    ],
)
def test_integer_fields_are_bounded(model: Any, field: str, low: int, high: int) -> None:
    assert getattr(model(**{field: low}), field) == low
    assert getattr(model(**{field: high}), field) == high
    for bad in (low - 1, high + 1):
        with pytest.raises(ValidationError, match=field):
            model(**{field: bad})


def test_open_ended_minimums() -> None:
    assert MessagesSettings(ws_frames_per_minute=10).ws_frames_per_minute == 10
    assert MessagesSettings(ws_max_connections_per_process=1).ws_max_connections_per_process == 1
    assert AccountSettings(avatar_max_bytes=1024).avatar_max_bytes == 1024
    for model, field, bad in (
        (MessagesSettings, "ws_frames_per_minute", 9),
        (MessagesSettings, "ws_max_connections_per_process", 0),
        (AccountSettings, "avatar_max_bytes", 1023),
    ):
        with pytest.raises(ValidationError, match=field):
            model(**{field: bad})


@pytest.mark.parametrize(
    "field",
    [
        "ws_auth_timeout_seconds",
        "ws_heartbeat_seconds",
        "ws_ack_timeout_seconds",
        "ws_send_timeout_seconds",
        "hub_reconnect_max_seconds",
    ],
)
@pytest.mark.parametrize("bad", [0, -1, math.inf, math.nan])
def test_timings_are_positive_and_finite(field: str, bad: float) -> None:
    with pytest.raises(ValidationError, match=field):
        MessagesSettings(**{field: bad})


def test_timings_accept_sub_second_values() -> None:
    messages = MessagesSettings(
        ws_auth_timeout_seconds=0.2,
        ws_heartbeat_seconds=0.5,
        ws_idle_timeout_seconds=1.0,
        ws_safety_poll_seconds=0.5,
        ws_ack_timeout_seconds=0.3,
    )

    assert messages.ws_heartbeat_seconds == 0.5


# --- Cross-field validators -------------------------------------------------------


def test_social_page_sizes_are_ordered() -> None:
    assert SocialSettings(page_size_default=50, page_size_max=50).page_size_default == 50
    with pytest.raises(ValidationError, match="page_size_default"):
        SocialSettings(page_size_default=51, page_size_max=50)
    with pytest.raises(ValidationError):
        SocialSettings(page_size_max=101)


def test_idle_timeout_covers_two_heartbeats() -> None:
    assert MessagesSettings(ws_heartbeat_seconds=10, ws_idle_timeout_seconds=20)
    with pytest.raises(ValidationError, match="ws_idle_timeout_seconds"):
        MessagesSettings(ws_heartbeat_seconds=10, ws_idle_timeout_seconds=19.9)


def test_safety_poll_is_not_shorter_than_a_heartbeat() -> None:
    assert MessagesSettings(ws_heartbeat_seconds=10, ws_safety_poll_seconds=10)
    with pytest.raises(ValidationError, match="ws_safety_poll_seconds"):
        MessagesSettings(ws_heartbeat_seconds=10, ws_safety_poll_seconds=9)


def test_fetch_concurrency_fits_the_database_pool() -> None:
    fits = _settings(
        database={"pool_size": 4, "max_overflow": 4}, messages={"ws_fetch_concurrency": 8}
    )
    assert fits.messages.ws_fetch_concurrency == 8
    with pytest.raises(ValidationError, match="ws_fetch_concurrency"):
        _settings(
            database={"pool_size": 4, "max_overflow": 3}, messages={"ws_fetch_concurrency": 8}
        )


def test_avatar_cap_fits_the_upload_limit() -> None:
    fits = _settings(storage={"max_upload_bytes": 2048}, account={"avatar_max_bytes": 2048})
    assert fits.account.avatar_max_bytes == 2048
    with pytest.raises(ValidationError, match="avatar_max_bytes"):
        _settings(storage={"max_upload_bytes": 2048}, account={"avatar_max_bytes": 4096})


# --- Moderation validators --------------------------------------------------------


@pytest.mark.parametrize(
    "rules",
    [
        ["blocked_terms", "link_limit"],
        ["acme.moderation:Spam", "blocked_terms"],
        ["acme.moderation:Rules.Nested"],
        [],
    ],
)
def test_rules_accept_builtin_names_and_import_paths(rules: list[str]) -> None:
    moderation = ModerationSettings(text_rules=rules, image_rules=rules)

    assert moderation.text_rules == rules
    assert moderation.image_rules == rules


@pytest.mark.parametrize(
    ("rules", "message"),
    [
        (["Blocked-Terms"], "built-in names"),
        (["acme.moderation"], "built-in names"),
        (["1rule"], "built-in names"),
        (["link_limit", "link_limit"], "twice"),
    ],
)
@pytest.mark.parametrize("field", ["text_rules", "image_rules"])
def test_invalid_rule_lists_fail(rules: list[str], message: str, field: str) -> None:
    with pytest.raises(ValidationError, match=message):
        ModerationSettings(**{field: rules})


@pytest.mark.parametrize("adapter", ["none", "mock", "acme.vision:Classifier"])
def test_image_adapter_accepts_builtins_and_import_paths(adapter: str) -> None:
    assert ModerationSettings(image_adapter=adapter).image_adapter == adapter


@pytest.mark.parametrize("adapter", ["", "disabled", "Mock", "acme.vision"])
def test_unknown_image_adapters_fail(adapter: str) -> None:
    with pytest.raises(ValidationError, match="image_adapter"):
        ModerationSettings(image_adapter=adapter)


def test_image_thresholds_are_scores_with_review_below_reject() -> None:
    thresholds = ModerationSettings(
        image_thresholds={"gore": {"review": 0.5, "reject": 0.5}}
    ).image_thresholds

    assert thresholds == {"gore": ImageLabelThreshold(review=0.5, reject=0.5)}
    for bad in (
        {"review": 0.9, "reject": 0.5},
        {"review": -0.1, "reject": 0.5},
        {"review": 0.1, "reject": 1.1},
        {"review": math.nan, "reject": 0.5},
        {"review": 0.1, "reject": math.inf},
        {"review": 0.1},
        {"review": 0.1, "reject": 0.2, "label": "x"},
    ):
        with pytest.raises(ValidationError):
            ModerationSettings(image_thresholds={"gore": bad})


def test_max_links_needs_exactly_one_entry_per_surface() -> None:
    complete = {surface.value: 0 for surface in ContentSurface}
    assert ModerationSettings(max_links=complete).max_links == complete

    missing = {key: value for key, value in complete.items() if key != "identity"}
    with pytest.raises(ValidationError, match="missing: \\['identity'\\]"):
        ModerationSettings(max_links=missing)
    with pytest.raises(ValidationError, match="unknown: \\['story'\\]"):
        ModerationSettings(max_links={**complete, "story": 1})
    with pytest.raises(ValidationError, match="negative"):
        ModerationSettings(max_links={**complete, "post": -1})


@pytest.mark.parametrize("domain", ["example.com", "bit.ly", "a-b.example.co.uk", "localhost"])
def test_blocked_link_domains_accept_host_names(domain: str) -> None:
    assert ModerationSettings(blocked_link_domains=[domain]).blocked_link_domains == [domain]


@pytest.mark.parametrize(
    "domain",
    ["Example.com", "https://example.com", "example.com/", "example.com:443", "-bad.com", ""],
)
def test_blocked_link_domains_reject_other_values(domain: str) -> None:
    with pytest.raises(ValidationError, match="blocked_link_domains"):
        ModerationSettings(blocked_link_domains=[domain])


def test_mock_image_labels_are_keyed_by_sha256_with_scores() -> None:
    digest = "ab" * 32
    labels = ModerationSettings(mock_image_labels={digest: {"nsfw": 0.95}}).mock_image_labels

    assert labels == {digest: {"nsfw": 0.95}}
    for bad in (
        {"AB" * 32: {"nsfw": 0.5}},
        {"abc": {"nsfw": 0.5}},
        {digest: {"nsfw": 1.5}},
        {digest: {"nsfw": -0.1}},
        {digest: {"nsfw": math.nan}},
    ):
        with pytest.raises(ValidationError, match="mock_image_labels"):
            ModerationSettings(mock_image_labels=bad)


def test_observation_settings_default_and_override() -> None:
    assert ObservationSettings().write_limit == _rule(120, 3600)
    assert ObservationSettings(write_limit={"limit": 1, "window_seconds": 1}).write_limit == _rule(
        1, 1
    )


def test_a_partial_rule_from_the_environment_keeps_the_other_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CIRCUIF_SOCIAL__COMMENT_LIMIT__LIMIT", "5")
    monkeypatch.setenv("CIRCUIF_MESSAGES__SEND_LIMIT__WINDOW_SECONDS", "10")
    monkeypatch.setenv("CIRCUIF_SUPPORT__CLOSE_LIMIT__LIMIT", "2")

    settings = _settings()

    assert settings.social.comment_limit == _rule(5, 3600)
    assert settings.messages.send_limit == _rule(30, 10)
    assert settings.support.close_limit == _rule(2, 3600)
    assert SocialSettings(post_limit={"limit": 9}).post_limit == _rule(9, 3600)
    with pytest.raises(ValidationError):
        SocialSettings(post_limit={"limit": 0})
