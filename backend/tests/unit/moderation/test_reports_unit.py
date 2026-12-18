"""Report queue pieces without I/O: the resolver registry, the follow-up queue, the
priority and category maps, and the request schemas of reports and tickets."""

# Turkish test texts: the dotless i is a real letter.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid
from typing import Any, ClassVar

import pytest
from pydantic import ValidationError

from app.core.moderation import ModerationCategory
from app.modules.settings.support_schemas import TicketCreate, TicketUpdate
from app.modules.social.enums import ModerationAction, ReportReason, ReportTargetType
from app.modules.social.holds import CATEGORY_REASONS, report_priority
from app.modules.social.report_schemas import ModerationNoteIn, ReportCreate, ResolveRequest
from app.modules.social.report_targets import (
    AfterCommit,
    MessageResolver,
    ResolverRegistry,
    UserResolver,
    default_resolvers,
)

# --- Resolver registry ----------------------------------------------------------------------


def test_default_resolvers_cover_every_target_type() -> None:
    registry = default_resolvers()

    assert registry.target_types == frozenset(ReportTargetType)
    for target_type in ReportTargetType:
        assert registry.get(target_type).target_type is target_type


def test_a_second_resolver_of_a_type_is_refused() -> None:
    registry = ResolverRegistry([UserResolver()])

    with pytest.raises(ValueError, match="already registered"):
        registry.register(UserResolver())


def test_a_missing_resolver_is_a_lookup_error() -> None:
    registry = ResolverRegistry([MessageResolver()])

    with pytest.raises(LookupError, match="post"):
        registry.get(ReportTargetType.POST)


class _NoType:
    async def resolve(self, *args: Any, **kwargs: Any) -> None:
        return None


class _SyncMethods:
    target_type: ClassVar[ReportTargetType] = ReportTargetType.POST

    def resolve(self, *args: Any, **kwargs: Any) -> None:
        return None


@pytest.mark.parametrize("resolver", [_NoType(), _SyncMethods()])
def test_a_resolver_must_follow_the_protocol(resolver: object) -> None:
    with pytest.raises(TypeError):
        ResolverRegistry([resolver])  # type: ignore[list-item]


# --- Follow-ups after the commit ------------------------------------------------------------


async def test_after_commit_runs_every_action_and_survives_failures() -> None:
    effects = AfterCommit()
    ran: list[str] = []

    async def first() -> None:
        ran.append("first")

    async def failing() -> None:
        msg = "storage unreachable at https://internal"
        raise RuntimeError(msg)

    async def last() -> None:
        ran.append("last")

    effects.add("first", first)
    effects.add("failing", failing)
    effects.add("last", last)

    await effects.run()

    assert ran == ["first", "last"]
    assert len(effects) == 3
    assert effects.names == ("first", "failing", "last")


# --- Priorities and categories --------------------------------------------------------------


@pytest.mark.parametrize(
    ("reason", "priority"),
    [
        (ReportReason.SENSITIVE_LOCATION, 0),
        (ReportReason.HARASSMENT, 1),
        (ReportReason.INAPPROPRIATE, 2),
        (ReportReason.COPYRIGHT, 2),
        (ReportReason.SPAM, 3),
        (ReportReason.MISINFORMATION, 3),
        (ReportReason.OTHER, 3),
    ],
)
def test_report_priority_by_reason(reason: ReportReason, priority: int) -> None:
    assert report_priority(reason) == priority


def test_every_category_maps_to_a_reason() -> None:
    assert CATEGORY_REASONS == {
        ModerationCategory.SPAM: ReportReason.SPAM,
        ModerationCategory.ABUSE: ReportReason.HARASSMENT,
        ModerationCategory.SENSITIVE_LOCATION: ReportReason.SENSITIVE_LOCATION,
        ModerationCategory.INAPPROPRIATE: ReportReason.INAPPROPRIATE,
        ModerationCategory.UNAVAILABLE: ReportReason.OTHER,
    }


# --- Request schemas ------------------------------------------------------------------------


def test_report_details_are_normalised() -> None:
    body = ReportCreate.model_validate(
        {
            "target_type": "post",
            "target_id": str(uuid.uuid4()),
            "reason": "spam",
            "details": "  Reklam\r\nyapıyor  ",
        }
    )

    assert body.details == "Reklam\nyapıyor"
    blank = ReportCreate.model_validate(
        {"target_type": "user", "target_id": str(uuid.uuid4()), "reason": "other", "details": " "}
    )
    assert blank.details is None


@pytest.mark.parametrize(
    "payload",
    [
        {"target_type": "photo", "reason": "spam"},
        {"target_type": "post", "reason": "rude"},
        {"target_type": "post", "reason": "spam", "details": "x" * 2001},
        {"target_type": "post", "reason": "spam", "details": "gizli\u202emetin"},
        {"target_type": "post", "reason": "spam", "extra": 1},
        {"target_type": "post"},
    ],
)
def test_invalid_reports_are_rejected(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ReportCreate.model_validate({"target_id": str(uuid.uuid4()), **payload})


def test_resolve_and_note_bodies() -> None:
    body = ResolveRequest.model_validate({"action": "ban_user", "note": " spam hesap "})
    assert (body.action, body.note) == (ModerationAction.BAN_USER, "spam hesap")
    assert ModerationNoteIn.model_validate({}).note is None
    with pytest.raises(ValidationError):
        ResolveRequest.model_validate({"action": "delete"})
    with pytest.raises(ValidationError):
        ResolveRequest.model_validate({"action": "dismiss", "note": "n" * 2001})
    with pytest.raises(ValidationError):
        ModerationNoteIn.model_validate({"note": "x", "reason": "y"})


def test_ticket_bounds() -> None:
    ticket = TicketCreate.model_validate(
        {"category": "bug", "subject": "  Harita  ", "body": "Harita açılmıyor, yardım."}
    )
    assert ticket.subject == "Harita"

    for payload in (
        {"subject": "ab"},
        {"subject": "s" * 201},
        {"subject": "iki\nsatır"},
        {"body": "kısa"},
        {"body": "b" * 5001},
        {"category": "billing"},
        {"priority": "high"},
    ):
        with pytest.raises(ValidationError):
            TicketCreate.model_validate(
                {
                    "category": "other",
                    "subject": "Bir konu",
                    "body": "Yeterince uzun bir açıklama.",
                    **payload,
                }
            )


def test_ticket_updates_refuse_nulls_and_unknown_statuses() -> None:
    assert TicketUpdate.model_validate({}).status is None
    update = TicketUpdate.model_validate({"status": "resolved", "response": " Çözüldü. "})
    assert (update.status, update.response) == ("resolved", "Çözüldü.")
    for payload in (
        {"status": None},
        {"response": None},
        {"status": "open"},
        {"response": ""},
        {"response": "r" * 5001},
    ):
        with pytest.raises(ValidationError):
            TicketUpdate.model_validate(payload)
