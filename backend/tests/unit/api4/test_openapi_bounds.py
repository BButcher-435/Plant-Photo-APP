"""Request schemas carry the effective bounds (contract 16.2; decision D86).

The constraint a generated client reads in ``openapi.json`` is the limit the
server enforces: for each field the document's ``maxLength``/``minLength``/
``pattern`` equal the setting default (or the constant), and the settings
can only tighten them.
"""

from __future__ import annotations

from typing import Any, Final

import pytest
from pydantic import ValidationError

from app.core.config import AccountSettings, MessagesSettings, SocialSettings
from app.modules.auth.schemas import RegisterRequest
from app.modules.observations.schemas import ObservationCreate
from app.modules.social.schemas import MAX_POST_PHOTOS

USERNAME_PATTERN: Final = "^[A-Za-z0-9_.]+$"


def _property(document: dict[str, Any], component: str, field: str) -> dict[str, Any]:
    schema: dict[str, Any] = document["components"]["schemas"][component]["properties"][field]
    # Optional fields: the bounds sit on the string branch.
    for branch in schema.get("anyOf", ()):
        if branch.get("type") == "string":
            return {**schema, **branch}
    return schema


@pytest.mark.parametrize(
    ("component", "field", "max_length", "min_length"),
    [
        ("ObservationCreate", "note", 2000, None),
        ("ApproveDecision", "comment", 1000, None),
        ("CorrectAndApproveDecision", "comment", 1000, None),
        ("RejectDecision", "comment", 1000, None),
        ("RegisterRequest", "display_name", 80, None),
        ("ProfileUpdate", "display_name", 80, None),
        ("PostCreate", "body", SocialSettings().post_body_max_chars, None),
        ("PostUpdate", "body", SocialSettings().post_body_max_chars, None),
        ("CommentCreate", "body", SocialSettings().comment_max_chars, 1),
        ("ProfileUpdate", "bio", AccountSettings().bio_max_chars, None),
        ("ProfileUpdate", "location_label", AccountSettings().location_label_max_chars, None),
        ("SendMessageRequest", "body", MessagesSettings().body_max_chars, None),
        ("ReportCreate", "details", 2000, None),
        ("ResolveRequest", "note", 2000, None),
        ("ModerationNoteIn", "note", 2000, None),
        ("TicketCreate", "subject", 200, 3),
        ("TicketCreate", "body", 5000, 10),
        ("TicketUpdate", "response", 5000, 1),
    ],
)
def test_text_fields_publish_their_effective_bounds(
    document: dict[str, Any],
    component: str,
    field: str,
    max_length: int,
    min_length: int | None,
) -> None:
    schema = _property(document, component, field)

    assert schema["maxLength"] == max_length
    assert schema.get("minLength") == min_length


@pytest.mark.parametrize("component", ["RegisterRequest", "ProfileUpdate"])
def test_usernames_publish_the_database_rule(document: dict[str, Any], component: str) -> None:
    schema = _property(document, component, "username")

    assert (schema["minLength"], schema["maxLength"], schema["pattern"]) == (
        3,
        30,
        USERNAME_PATTERN,
    )


def test_post_photos_publish_their_effective_bounds(document: dict[str, Any]) -> None:
    schema = _property(document, "PostCreate", "media_ids")

    assert schema["maxItems"] == MAX_POST_PHOTOS == 4
    assert schema["uniqueItems"] is True
    assert schema["items"] == {"type": "string", "format": "uuid"}


@pytest.mark.parametrize("component", ["PostCreate", "PostUpdate"])
def test_post_visibility_publishes_the_user_post_audiences(
    document: dict[str, Any], component: str
) -> None:
    schema = _property(document, component, "visibility")
    branches = schema.get("anyOf", [schema])

    assert {value for branch in branches for value in branch.get("enum", ())} == {
        "public",
        "followers",
    }


def test_the_photo_setting_defaults_to_the_schema_bound_and_only_tightens() -> None:
    assert SocialSettings().max_post_photos == MAX_POST_PHOTOS
    assert SocialSettings.model_validate({"max_post_photos": 1}).max_post_photos == 1
    # A larger value would be refused by the request schema anyway: the setting may not
    # promise more photos than the document allows.
    with pytest.raises(ValidationError, match="max_post_photos"):
        SocialSettings.model_validate({"max_post_photos": MAX_POST_PHOTOS + 1})


def test_the_text_settings_default_to_the_schema_bounds_and_only_tighten() -> None:
    assert SocialSettings().post_body_max_chars == 5000
    assert SocialSettings().comment_max_chars == 2000
    assert AccountSettings().bio_max_chars == 500
    assert AccountSettings().location_label_max_chars == 120
    assert MessagesSettings().body_max_chars == 4000
    for factory, field, ceiling in (
        (SocialSettings, "post_body_max_chars", 5000),
        (SocialSettings, "comment_max_chars", 2000),
        (AccountSettings, "bio_max_chars", 500),
        (AccountSettings, "location_label_max_chars", 120),
        (MessagesSettings, "body_max_chars", 4000),
    ):
        with pytest.raises(ValidationError):
            factory.model_validate({field: ceiling + 1})
        assert getattr(factory.model_validate({field: 1}), field) == 1


def test_a_note_is_bounded_after_normalisation() -> None:
    base = {
        "media_id": "0193b7c4-0000-7000-8000-000000000001",
        "latitude": 38.5,
        "longitude": 27.5,
        "location_source": "device_gps",
        "observed_at": "2026-04-12T09:30:00Z",
    }

    padded = ObservationCreate.model_validate({**base, "note": "  " + "a" * 2000 + "\r\n"})
    assert padded.note == "a" * 2000
    with pytest.raises(ValidationError) as caught:
        ObservationCreate.model_validate({**base, "note": "a" * 2001})
    assert caught.value.errors()[0]["loc"] == ("note",)
    # Oversized raw input is refused before any normalisation work.
    with pytest.raises(ValidationError):
        ObservationCreate.model_validate({**base, "note": " " * 9000})


def test_usernames_are_checked_after_the_surrounding_whitespace_is_removed() -> None:
    base = {"email": "ali@example.org", "password": "Kizilcam-Orman-2026"}

    assert RegisterRequest.model_validate({**base, "username": " " + "a" * 30 + "\n"}).username == (
        "a" * 30
    )
    for invalid in ("a" * 31, "ab", "ali veli", "çiçek"):
        with pytest.raises(ValidationError) as caught:
            RegisterRequest.model_validate({**base, "username": invalid})
        assert caught.value.errors()[0]["loc"] == ("username",)
    with pytest.raises(ValidationError):
        RegisterRequest.model_validate({**base, "username": 42})
