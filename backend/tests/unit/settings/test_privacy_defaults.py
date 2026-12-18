"""The settings service's privacy defaults match the ``user_settings`` model."""

from __future__ import annotations

from app.modules.settings.models import UserSettings
from app.modules.settings.service import DEFAULT_PRIVACY, preference_allows


def _column_default(name: str) -> object:
    column = UserSettings.__table__.c[name]
    assert column.default is not None
    return getattr(column.default, "arg", None)


def test_the_default_privacy_is_the_column_defaults() -> None:
    assert DEFAULT_PRIVACY.profile_visibility == _column_default("profile_visibility")
    assert DEFAULT_PRIVACY.show_in_leaderboards == _column_default("show_in_leaderboards")
    assert DEFAULT_PRIVACY.show_journal_publicly == _column_default("show_journal_publicly")
    assert DEFAULT_PRIVACY.messages_from == _column_default("messages_from")


def test_preferences_only_disable_with_an_explicit_false() -> None:
    assert preference_allows({}, "post_liked") is True
    assert preference_allows({"post_liked": 0}, "post_liked") is True
    assert preference_allows({"post_liked": False}, "post_liked") is False
    assert preference_allows({"post_liked": {"in_app": False}}, "post_liked") is False
    assert preference_allows({"post_liked": {"in_app": False}}, "post_liked", "push") is True
