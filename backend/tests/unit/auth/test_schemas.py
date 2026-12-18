"""Request validation and response models of the auth API."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.enums import UserRole
from app.core.schemas import PublicSchema
from app.modules.auth.enums import UserStatus
from app.modules.auth.schemas import (
    AuthResponse,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RefreshResponse,
    RegisterRequest,
    TokenPair,
    UserMe,
    normalize_display_name,
)
from app.modules.auth.service import AccountView


def _register(**overrides: Any) -> RegisterRequest:
    body: dict[str, Any] = {
        "email": "ali@example.org",
        "password": "Kizilcam-Orman-2026",
        "username": "ali_veli",
    }
    body.update(overrides)
    return RegisterRequest.model_validate(body)


@pytest.mark.parametrize(
    "username", ["abc", "Ali.Veli_42", "a" * 30, "  spaced_out  ", "trailing_newline\n"]
)
def test_usernames_follow_the_database_rule(username: str) -> None:
    assert _register(username=username).username == username.strip()


@pytest.mark.parametrize(
    "username",
    ["ab", "a" * 31, "ali veli", "ali-veli", "çiçek", "al\ni", "ali\u200b", "", "a@b"],
)
def test_usernames_outside_the_database_rule_are_rejected(username: str) -> None:
    with pytest.raises(ValidationError):
        _register(username=username)


def test_display_names_are_normalised_and_blank_ones_dropped() -> None:
    assert _register(display_name="  Ali  Veli ").display_name == "Ali  Veli"
    # NFKC: the full-width letters become plain ones.
    assert _register(display_name="\uff21li").display_name == "Ali"
    assert _register(display_name="   ").display_name is None
    assert _register(display_name=None).display_name is None
    assert _register(display_name="Çiçek Ağac\u0131 🌸").display_name == "Çiçek Ağac\u0131 🌸"


@pytest.mark.parametrize(
    "display_name",
    [
        "Ali\nVeli",
        "Ali\tVeli",
        "Ali\x00",
        "evil\u202etxt.exe",
        "a" * 81,
        "\u2066Ali\u2069",
        # Invisible operators, the byte order mark and interlinear annotations
        # hide or overlay text (app.core.text.normalize_user_text rejects them).
        "Ali\u2060Veli",
        "A\u2061B",
        "Ali\u2064",
        "Ali\ufeffVeli",
        "Ali\ufff9Destek\ufffa\ufffb",
    ],
)
def test_display_names_with_controls_or_too_long_are_rejected(display_name: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        _register(display_name=display_name)

    assert [error["loc"] for error in excinfo.value.errors()] == [("display_name",)]


@pytest.mark.parametrize("separator", ["\u2028", "\u2029"])
def test_display_names_with_a_line_or_paragraph_separator_are_rejected(separator: str) -> None:
    """U+2028 and U+2029 render as line breaks, so a single-line name refuses them like LF."""
    with pytest.raises(ValidationError) as excinfo:
        _register(display_name=f"Ayşe{separator}Y\u0131lmaz")

    assert [error["loc"] for error in excinfo.value.errors()] == [("display_name",)]
    with pytest.raises(ValueError, match="single line"):
        normalize_display_name(f"Ayşe{separator}Y\u0131lmaz")
    # Surrounding separators are whitespace and are removed like spaces.
    assert normalize_display_name(f"{separator}Ayşe Y\u0131lmaz{separator}") == "Ayşe Y\u0131lmaz"


@pytest.mark.parametrize(
    "model",
    [RegisterRequest, LoginRequest, RefreshRequest, LogoutRequest],
)
def test_request_bodies_reject_unknown_fields(model: type[Any]) -> None:
    body = {
        "email": "ali@example.org",
        "password": "Kizilcam-Orman-2026",
        "username": "ali_veli",
        "refresh_token": "x",
    }
    fields = set(model.model_fields)
    with pytest.raises(ValidationError) as error:
        model.model_validate({**{k: v for k, v in body.items() if k in fields}, "role": "expert"})

    assert error.value.errors()[0]["type"] == "extra_forbidden"


def test_input_sizes_are_bounded() -> None:
    with pytest.raises(ValidationError):
        LoginRequest(email="a@example.org", password="x" * 1025)
    with pytest.raises(ValidationError):
        LoginRequest(email="a@example.org", password="")
    with pytest.raises(ValidationError):
        RefreshRequest(refresh_token="x" * 257)
    with pytest.raises(ValidationError):
        _register(email="a" * 321)
    # The registration password length is the policy's business (too_long).
    assert len(_register(password="x" * 300).password) == 300


def test_response_models_are_public_schemas() -> None:
    for model in (TokenPair, UserMe, AuthResponse, RefreshResponse):
        assert issubclass(model, PublicSchema)


def test_token_pair_is_an_oauth_bearer_pair() -> None:
    pair = TokenPair(access_token="a", expires_in=900, refresh_token="r", refresh_expires_in=60)

    assert pair.model_dump() == {
        "access_token": "a",
        "token_type": "bearer",
        "expires_in": 900,
        "refresh_token": "r",
        "refresh_expires_in": 60,
    }


def test_user_me_is_built_from_the_account_view() -> None:
    account = AccountView(
        id=uuid.uuid4(),
        email="ali@example.org",
        role=UserRole.EXPERT,
        status=UserStatus.ACTIVE,
        username="ali",
        display_name=None,
        avatar_url="https://cdn.example/derived/avatar/2026/12/m/thumb_256.webp",
        specialties=("flower", "tree"),
    )

    me = UserMe.model_validate(account)

    assert me.model_dump(mode="json") == {
        "id": str(account.id),
        "email": "ali@example.org",
        "role": "expert",
        "status": "active",
        "username": "ali",
        "display_name": None,
        "avatar_url": "https://cdn.example/derived/avatar/2026/12/m/thumb_256.webp",
        "specialties": ["flower", "tree"],
    }
    # The e-mail address is kept out of reprs (and so out of logged objects).
    assert "ali@example.org" not in repr(account)
