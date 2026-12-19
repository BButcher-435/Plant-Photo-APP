"""Request bodies of the settings and account API (contract 9.2-9.7)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.enums import LocationVisibility
from app.modules.settings.enums import ThemePreference
from app.modules.settings.schemas import (
    BIO_MAX_LENGTH,
    LOCATION_LABEL_MAX_LENGTH,
    NOTIFICATION_ITEMS_MAX,
    NotificationPreferencesUpdate,
    PasswordChange,
    PasswordConfirmation,
    ProfileUpdate,
    SettingsUpdate,
)
from app.modules.settings.service import SETTINGS_FIELDS, SUPPORTED_LANGUAGES


def test_a_settings_update_names_only_the_given_fields() -> None:
    update = SettingsUpdate.model_validate({"theme": "dark", "location_precision": "hidden"})

    assert update.model_dump(exclude_unset=True) == {
        "theme": ThemePreference.DARK,
        "location_precision": LocationVisibility.HIDDEN,
    }


def test_the_settings_update_accepts_exactly_the_settings_fields() -> None:
    assert set(SettingsUpdate.model_fields) == set(SETTINGS_FIELDS)


@pytest.mark.parametrize("field", SETTINGS_FIELDS)
def test_no_settings_field_may_be_null(field: str) -> None:
    with pytest.raises(ValidationError, match="may not be null"):
        SettingsUpdate.model_validate({field: None})


@pytest.mark.parametrize(
    "body",
    [
        {"language": "de"},
        {"theme": "sepia"},
        {"messages_from": "anyone"},
        {"profile_visibility": "secret"},
        {"location_precision": "approximate"},
        {"show_in_leaderboards": "maybe"},
        {"notification_preferences": {}},
        {"user_id": "00000000-0000-0000-0000-000000000000"},
    ],
)
def test_unknown_values_and_fields_are_rejected(body: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SettingsUpdate.model_validate(body)


@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
def test_every_supported_language_is_accepted(language: str) -> None:
    assert SettingsUpdate.model_validate({"language": language}).language == language


def test_an_empty_settings_update_is_valid_for_the_router_to_refuse() -> None:
    assert SettingsUpdate.model_validate({}).model_dump(exclude_unset=True) == {}


def test_notification_kinds_may_appear_only_once() -> None:
    with pytest.raises(ValidationError, match="only once"):
        NotificationPreferencesUpdate.model_validate(
            {
                "items": [
                    {"kind": "post_liked", "in_app": False},
                    {"kind": "post_liked", "in_app": True},
                ]
            }
        )


@pytest.mark.parametrize(
    "items",
    [
        [],
        [{"kind": "", "in_app": True}],
        [{"kind": "k" * 65, "in_app": True}],
        [{"kind": "post_liked"}],
        [{"kind": "post_liked", "in_app": True, "push": False}],
        [{"kind": f"kind_{index}", "in_app": True} for index in range(NOTIFICATION_ITEMS_MAX + 1)],
    ],
)
def test_malformed_notification_items_are_rejected(items: list[dict[str, object]]) -> None:
    with pytest.raises(ValidationError):
        NotificationPreferencesUpdate.model_validate({"items": items})


def test_profile_texts_are_normalised_and_blank_clears() -> None:
    update = ProfileUpdate.model_validate(
        {
            "username": "  Doga.Gezgini ",
            "display_name": "  Doğa   Gezgini ",
            "bio": "   ",
            "location_label": None,
        }
    )

    assert update.username == "Doga.Gezgini"
    assert update.display_name is not None
    assert update.display_name.strip() == update.display_name
    assert update.bio is None
    assert update.location_label is None
    assert set(update.model_fields_set) == {"username", "display_name", "bio", "location_label"}


def test_the_username_may_not_be_null() -> None:
    with pytest.raises(ValidationError, match="may not be null"):
        ProfileUpdate.model_validate({"username": None})


@pytest.mark.parametrize("username", ["ab", "with space", "ümlaut", "x" * 31])
def test_invalid_usernames_are_rejected(username: str) -> None:
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"username": username})


def test_profile_texts_respect_the_column_widths() -> None:
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"bio": "b" * (BIO_MAX_LENGTH + 1)})
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"location_label": "l" * (LOCATION_LABEL_MAX_LENGTH + 1)})
    assert ProfileUpdate.model_validate({"bio": "b" * BIO_MAX_LENGTH}).bio == "b" * BIO_MAX_LENGTH


def test_the_location_label_is_a_single_line() -> None:
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"location_label": "Ankara\nÇankaya"})


def test_control_and_bidirectional_characters_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"bio": "gizli\u202emetin"})
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"display_name": "ad\x00soyad"})


@pytest.mark.parametrize(
    "display_name",
    ["Ali\u2060Veli", "A\u2061B", "Ali\u2064", "Ali\ufeffVeli", "Ali\ufff9Destek\ufffa\ufffb"],
)
def test_display_names_with_invisible_formatting_characters_are_rejected(
    display_name: str,
) -> None:
    """Invisible operators, the byte order mark and interlinear annotations hide or overlay text."""
    with pytest.raises(ValidationError) as excinfo:
        ProfileUpdate.model_validate({"display_name": display_name})

    assert [error["loc"] for error in excinfo.value.errors()] == [("display_name",)]


@pytest.mark.parametrize("display_name", ["Ayşe\u2028Y\u0131lmaz", "Ayşe\u2029Y\u0131lmaz"])
def test_display_names_with_a_line_or_paragraph_separator_are_rejected(display_name: str) -> None:
    """U+2028 and U+2029 render as line breaks: a display name is a single line."""
    with pytest.raises(ValidationError) as excinfo:
        ProfileUpdate.model_validate({"display_name": display_name})

    assert [error["loc"] for error in excinfo.value.errors()] == [("display_name",)]


@pytest.mark.parametrize(
    "body",
    [
        {"current_password": "", "new_password": "yeni-parola-123"},
        {"current_password": "eski-parola-123"},
        {"current_password": "eski", "new_password": "yeni", "email": "x@example.com"},
    ],
)
def test_password_changes_need_both_passwords(body: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        PasswordChange.model_validate(body)


def test_a_confirmation_needs_a_non_empty_password() -> None:
    with pytest.raises(ValidationError):
        PasswordConfirmation.model_validate({"password": ""})
    assert PasswordConfirmation.model_validate({"password": "parola"}).password == "parola"
