"""Request bodies: normalisation of message text and the valid combinations."""

from __future__ import annotations

import uuid

import pydantic
import pytest

from app.core.config import Settings
from app.modules.messages.enums import MessageKind
from app.modules.messages.router import _draft
from app.modules.messages.schemas import (
    ReadRequest,
    SendMessageRequest,
    UpdateConversationRequest,
)
from app.modules.messages.service import InvalidMessageError


def _request(**fields: object) -> SendMessageRequest:
    return SendMessageRequest.model_validate(
        {"client_message_id": str(uuid.uuid4()), "kind": "text", **fields}
    )


def test_bodies_are_normalised() -> None:
    assert _request(body="  bir\r\niki \r ").body == "bir\niki"
    assert _request(body="a\n\n\n\n\nb").body == "a\n\n\nb"
    assert _request(body="   ").body is None
    assert _request(body=None).body is None


@pytest.mark.parametrize("body", ["a\u0000b", "a\u202eb", "a\u2066b", "a\ufeffb", "x" * 4001])
def test_unsafe_or_overlong_bodies_are_rejected(body: str) -> None:
    with pytest.raises(pydantic.ValidationError):
        _request(body=body)


def test_unknown_fields_and_negative_read_markers_are_rejected() -> None:
    with pytest.raises(pydantic.ValidationError):
        _request(body="a", sender_id=str(uuid.uuid4()))
    with pytest.raises(pydantic.ValidationError):
        ReadRequest.model_validate({"up_to_seq": -1})
    assert ReadRequest.model_validate({"up_to_seq": 0}).up_to_seq == 0
    with pytest.raises(pydantic.ValidationError):
        UpdateConversationRequest.model_validate({"pinned": True})
    empty = UpdateConversationRequest.model_validate({})
    assert (empty.is_muted, empty.is_archived) == (None, None)


MEDIA = str(uuid.uuid4())
OBSERVATION = str(uuid.uuid4())


@pytest.mark.parametrize(
    ("kind", "fields", "valid"),
    [
        ("text", {"body": "a"}, True),
        ("text", {}, False),
        ("text", {"body": "a", "media_id": MEDIA}, False),
        ("text", {"body": "a", "observation_id": OBSERVATION}, False),
        ("image", {"media_id": MEDIA}, True),
        ("image", {"media_id": MEDIA, "body": "caption"}, True),
        ("image", {}, False),
        ("image", {"media_id": MEDIA, "observation_id": OBSERVATION}, False),
        ("observation_card", {"observation_id": OBSERVATION}, True),
        ("observation_card", {"observation_id": OBSERVATION, "body": "yorum"}, True),
        ("observation_card", {}, False),
        ("observation_card", {"observation_id": OBSERVATION, "media_id": MEDIA}, False),
    ],
)
def test_the_combination_matrix(kind: str, fields: dict[str, str], valid: bool) -> None:
    request = _request(kind=kind, **fields)
    if valid:
        draft = _draft(request, Settings())
        assert draft.kind is MessageKind(kind)
        assert draft.client_message_id == request.client_message_id
    else:
        with pytest.raises(InvalidMessageError):
            _draft(request, Settings())


def test_the_configured_body_limit_tightens_the_column_width() -> None:
    settings = Settings()
    tight = settings.model_copy(
        update={"messages": settings.messages.model_copy(update={"body_max_chars": 5})}
    )
    assert _draft(_request(body="12345"), tight).body == "12345"
    with pytest.raises(InvalidMessageError):
        _draft(_request(body="123456"), tight)


def test_a_draft_never_shows_its_body_in_a_repr() -> None:
    draft = _draft(_request(body="gizli metin"), Settings())
    assert "gizli" not in repr(draft)
