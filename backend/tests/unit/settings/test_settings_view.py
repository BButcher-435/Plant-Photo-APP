"""The settings view defaults and the canonical notification preferences (D52)."""

from __future__ import annotations

import dataclasses
import uuid

import pytest

from app.core.moderation import ContentSurface
from app.modules.notifications.enums import NotificationKind
from app.modules.settings import service
from app.modules.settings.account import _moderation_subjects
from app.modules.settings.models import UserSettings


def _column_default(name: str) -> object:
    column = UserSettings.__table__.c[name]
    assert column.default is not None
    return getattr(column.default, "arg", None)


def test_the_default_settings_are_the_column_defaults() -> None:
    defaults = dataclasses.asdict(service.DEFAULT_SETTINGS)

    assert tuple(defaults) == service.SETTINGS_FIELDS
    for name, value in defaults.items():
        assert value == _column_default(name), name


def test_the_default_language_is_supported() -> None:
    assert service.DEFAULT_SETTINGS.language in service.SUPPORTED_LANGUAGES


def test_only_the_in_app_channel_exists() -> None:
    assert service.NOTIFICATION_CHANNELS == (service.IN_APP_CHANNEL,) == ("in_app",)


@pytest.mark.parametrize("kind", list(NotificationKind))
def test_every_kind_round_trips_through_the_canonical_form(kind: NotificationKind) -> None:
    other = {"badge_awarded": {"in_app": False}} if kind != "badge_awarded" else {}

    disabled = service._canonical_preferences(other, {kind: False})
    assert disabled[kind] == {"in_app": False}
    assert service.preference_allows(disabled, kind) is False

    enabled = service._canonical_preferences(disabled, {kind: True})
    assert kind not in enabled
    assert service.preference_allows(enabled, kind) is True
    assert enabled == other


def test_enabling_replaces_any_legacy_form_and_keeps_other_kinds() -> None:
    stored = {
        "post_liked": False,
        "new_follower": {"in_app": False, "push": True},
        "unknown_legacy": "kept",
    }

    updated = service._canonical_preferences(stored, {"post_liked": True, "new_follower": False})

    assert updated == {"new_follower": {"in_app": False}, "unknown_legacy": "kept"}
    assert stored["post_liked"] is False


def test_an_unchanged_switch_gives_an_equal_document() -> None:
    stored = {"post_liked": {"in_app": False}}

    assert service._canonical_preferences(stored, {"post_liked": False}) == stored
    assert service._canonical_preferences({}, {"post_liked": True}) == {}


def test_only_changed_non_null_fields_are_moderated_on_their_surface() -> None:
    user_id = uuid.uuid4()

    subjects = _moderation_subjects(
        user_id,
        {
            "username": "yeni_ad",
            "bio": "Yeni biyografi",
            "display_name": None,
            "location_label": "Bursa",
        },
    )

    assert [(subject.surface, subject.text) for subject in subjects] == [
        (ContentSurface.PROFILE, "Yeni biyografi"),
        (ContentSurface.PROFILE, "Bursa"),
        (ContentSurface.IDENTITY, "yeni_ad"),
    ]
    assert all(subject.author_id == user_id for subject in subjects)


def test_the_display_name_is_an_identity_text() -> None:
    (subject,) = _moderation_subjects(uuid.uuid4(), {"display_name": "Yeni Ad"})

    assert subject.surface is ContentSurface.IDENTITY
