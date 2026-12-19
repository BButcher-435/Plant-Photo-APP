"""Help and support API (prefix-less, tags ``help``; contract 9.8 and 9.9).

Help (anonymous allowed, the public read limit, ``lang=tr|en`` with default
``tr`` and anything else 422; ``Cache-Control: public,
max-age=<support.help_cache_seconds>``):

* ``GET /help/guide`` - the usage guide (``help_content/guide.json``).
* ``GET /help/verification-rules`` - how observations are verified: the
  built-in rules in pipeline order with their step, error policy and score
  weight, the public thresholds, every verification outcome, every rejection
  reason and the location generalisation (H3 resolutions and average cell
  edges). Detection thresholds, moderation parameters, adapter names and
  external endpoints are never exposed (decision D53).

Support tickets (an authenticated user's own tickets; ``Cache-Control:
no-store`` on every answer):

* ``POST /support/tickets`` (limiter ``support-ticket``): 201 ``TicketOut``;
  409 ``too_many_open_tickets`` at ``support.max_open_tickets`` open or
  in-progress tickets.
* ``GET /support/tickets?status&cursor&limit`` - own tickets, newest first.
* ``GET /support/tickets/{ticket_id}`` - own ticket, else 404
  ``ticket_not_found``.
* ``POST /support/tickets/{ticket_id}/close`` (limiter ``support-close``):
  idempotent close.

The object is mounted by ``app.api.router``; the moderators' side is
:mod:`app.modules.settings.admin_router`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Final

import h3
from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import get_db_session, get_read_db_session
from app.core.limits import enforce_user_limit
from app.core.no_store import NoStoreRoute
from app.core.pagination import MAX_CURSOR_LENGTH, MAX_PAGE_LIMIT, CursorCodecDep, CursorPage
from app.core.public_read import public_read_rate_limit
from app.core.schemas import PublicSchema
from app.modules.auth.dependencies import CurrentPrincipal
from app.modules.observations.enums import ObservationStatus, RejectionReason, VerificationStep
from app.modules.observations.verification.catalog import BUILTIN_RULE_TYPES, describe_pipeline
from app.modules.observations.verification.rules import OnError
from app.modules.settings import support
from app.modules.settings.enums import TicketStatus
from app.modules.settings.help import (
    DEFAULT_HELP_LANGUAGE,
    GUIDE,
    VERIFICATION_TEXTS,
    HelpLanguage,
    VerificationTexts,
)
from app.modules.settings.support_schemas import TicketCreate, TicketOut

__all__ = [
    "CLOSE_LIMITER",
    "TICKET_LIMITER",
    "NoStoreRoute",
    "check_verification_texts",
    "page_limit",
    "router",
    "ticket_out",
]

TICKET_LIMITER: Final = "support-ticket"
CLOSE_LIMITER: Final = "support-close"
_EDGE_DECIMALS: Final = 1

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
ReadSessionDep = Annotated[AsyncSession, Depends(get_read_db_session)]
LanguageParam = Annotated[HelpLanguage, Query(description="Language of the texts: tr or en")]
LimitParam = Annotated[
    int | None,
    Query(ge=1, le=MAX_PAGE_LIMIT, description="Items per page (at most social.page_size_max)"),
]
CursorParam = Annotated[
    str | None,
    Query(
        min_length=1,
        max_length=MAX_CURSOR_LENGTH,
        description="Opaque cursor from the previous page's next_cursor",
    ),
]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _now() -> datetime:
    return datetime.now(UTC)


def page_limit(settings: Settings, requested: int | None) -> int:
    """The page size: ``social.page_size_default``, at most ``social.page_size_max``."""
    if requested is None:
        return settings.social.page_size_default
    return min(requested, settings.social.page_size_max)


# --- Help -----------------------------------------------------------------------------------


class HelpSectionOut(PublicSchema):
    id: str
    title: str
    body: str


class HelpGuideOut(PublicSchema):
    """The usage guide in one language (plain text with simple Markdown)."""

    lang: HelpLanguage
    version: str
    sections: list[HelpSectionOut]


class VerificationRuleOut(PublicSchema):
    """One built-in verification rule; ``weight`` is ``null`` for a gate (no score)."""

    name: str
    version: str
    step: VerificationStep
    on_error: OnError
    weight: float | None
    title: str
    description: str


class VerificationThresholdsOut(PublicSchema):
    auto_verify_threshold: float
    min_prediction_confidence: float
    habitat_max_distance_km: float


class VerificationOutcomeOut(PublicSchema):
    status: ObservationStatus
    title: str
    description: str


class RejectionReasonOut(PublicSchema):
    code: RejectionReason
    title: str
    description: str


class LocationPrivacyOut(PublicSchema):
    """The H3 resolutions of generalised locations and their average cell edge (km)."""

    sensitive_cell_resolution: int
    sensitive_cell_edge_km: float
    generalized_cell_resolution: int
    generalized_cell_edge_km: float
    title: str
    description: str


class VerificationRulesOut(PublicSchema):
    """How observations are verified (no detection parameter, adapter or endpoint)."""

    lang: HelpLanguage
    version: str
    rules: list[VerificationRuleOut]
    thresholds: VerificationThresholdsOut
    outcomes: list[VerificationOutcomeOut]
    rejection_reasons: list[RejectionReasonOut]
    location_privacy: LocationPrivacyOut


def check_verification_texts(texts: VerificationTexts) -> None:
    """Every built-in rule, observation status and rejection reason has texts (else ValueError).

    Runs when this module is imported, so incomplete help content fails start-up.
    """
    missing = sorted(
        [f"rule {rule.name}" for rule in BUILTIN_RULE_TYPES if rule.name not in texts.rules]
        + [f"outcome {value}" for value in ObservationStatus if value not in texts.outcomes]
        + [
            f"rejection reason {value}"
            for value in RejectionReason
            if value not in texts.rejection_reasons
        ]
    )
    if missing:
        msg = f"verification help texts are missing: {missing}"
        raise ValueError(msg)


check_verification_texts(VERIFICATION_TEXTS)


def _edge_km(resolution: int) -> float:
    edge = float(h3.average_hexagon_edge_length(resolution, unit="km"))
    return round(edge, _EDGE_DECIMALS)


def verification_rules_out(settings: Settings, language: HelpLanguage) -> VerificationRulesOut:
    """The verification-rules page in ``language`` for the configured pipeline."""
    pipeline = describe_pipeline(settings)
    texts = VERIFICATION_TEXTS
    privacy = texts.location_privacy
    return VerificationRulesOut(
        lang=language,
        version=texts.version,
        rules=[
            VerificationRuleOut(
                name=rule.name,
                version=rule.version,
                step=rule.step,
                on_error=rule.on_error,
                weight=rule.weight,
                title=texts.rule(rule.name).title.get(language),
                description=texts.rule(rule.name).description.get(language),
            )
            for rule in pipeline.rules
        ],
        thresholds=VerificationThresholdsOut(
            auto_verify_threshold=pipeline.auto_verify_threshold,
            min_prediction_confidence=pipeline.min_prediction_confidence,
            habitat_max_distance_km=pipeline.habitat_max_distance_km,
        ),
        outcomes=[
            VerificationOutcomeOut(
                status=value,
                title=texts.outcomes[value].title.get(language),
                description=texts.outcomes[value].description.get(language),
            )
            for value in ObservationStatus
        ],
        rejection_reasons=[
            RejectionReasonOut(
                code=value,
                title=texts.rejection_reasons[value].title.get(language),
                description=texts.rejection_reasons[value].description.get(language),
            )
            for value in RejectionReason
        ],
        location_privacy=LocationPrivacyOut(
            sensitive_cell_resolution=pipeline.sensitive_cell_resolution,
            sensitive_cell_edge_km=_edge_km(pipeline.sensitive_cell_resolution),
            generalized_cell_resolution=pipeline.generalized_cell_resolution,
            generalized_cell_edge_km=_edge_km(pipeline.generalized_cell_resolution),
            title=privacy.title.get(language),
            description=privacy.description.get(language),
        ),
    )


def _cache_publicly(response: Response, settings: Settings) -> None:
    response.headers["Cache-Control"] = f"public, max-age={settings.support.help_cache_seconds}"


router = APIRouter(tags=["help"])
_help_routes = APIRouter(dependencies=[Depends(public_read_rate_limit)])
_support_routes = APIRouter(route_class=NoStoreRoute)


@_help_routes.get("/help/guide", response_model=HelpGuideOut)
async def get_guide(
    request: Request, response: Response, lang: LanguageParam = DEFAULT_HELP_LANGUAGE
) -> HelpGuideOut:
    """The usage guide."""
    _cache_publicly(response, _settings(request))
    return HelpGuideOut(
        lang=lang,
        version=GUIDE.version,
        sections=[
            HelpSectionOut(
                id=section.id, title=section.title.get(lang), body=section.body.get(lang)
            )
            for section in GUIDE.sections
        ],
    )


@_help_routes.get("/help/verification-rules", response_model=VerificationRulesOut)
async def get_verification_rules(
    request: Request, response: Response, lang: LanguageParam = DEFAULT_HELP_LANGUAGE
) -> VerificationRulesOut:
    """How observations are verified."""
    settings = _settings(request)
    _cache_publicly(response, settings)
    return verification_rules_out(settings, lang)


# --- Support tickets ------------------------------------------------------------------------


def ticket_out(ticket: support.TicketRow) -> TicketOut:
    return TicketOut(
        id=ticket.id,
        category=ticket.category,
        subject=ticket.subject,
        body=ticket.body,
        status=ticket.status,
        response=ticket.response,
        responded_at=ticket.responded_at,
        resolved_at=ticket.resolved_at,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
    )


@_support_routes.post(
    "/support/tickets", status_code=status.HTTP_201_CREATED, response_model=TicketOut
)
async def create_ticket(
    body: TicketCreate, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> TicketOut:
    """Open a support ticket."""
    settings = _settings(request)
    await enforce_user_limit(TICKET_LIMITER, settings.support.ticket_limit, principal.user_id)
    ticket = await support.create_ticket(
        session,
        principal.user_id,
        category=body.category,
        subject=body.subject,
        body=body.body,
        max_open=settings.support.max_open_tickets,
    )
    await session.commit()
    return ticket_out(ticket)


@_support_routes.get("/support/tickets", response_model=CursorPage[TicketOut])
async def list_tickets(
    principal: CurrentPrincipal,
    session: ReadSessionDep,
    *,
    request: Request,
    codec: CursorCodecDep,
    ticket_status: Annotated[TicketStatus | None, Query(alias="status")] = None,
    limit: LimitParam = None,
    cursor: CursorParam = None,
) -> CursorPage[TicketOut]:
    """The caller's own tickets, newest first."""
    rows, next_cursor = await support.list_own_tickets(
        session,
        principal.user_id,
        status=ticket_status,
        limit=page_limit(_settings(request), limit),
        codec=codec,
        cursor=cursor,
    )
    return CursorPage[TicketOut](items=[ticket_out(row) for row in rows], next_cursor=next_cursor)


@_support_routes.get("/support/tickets/{ticket_id}", response_model=TicketOut)
async def get_ticket(
    ticket_id: uuid.UUID, principal: CurrentPrincipal, session: ReadSessionDep
) -> TicketOut:
    """One of the caller's own tickets."""
    return ticket_out(await support.get_own_ticket(session, principal.user_id, ticket_id))


@_support_routes.post("/support/tickets/{ticket_id}/close", response_model=TicketOut)
async def close_ticket(
    ticket_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> TicketOut:
    """Close one of the caller's own tickets (idempotent)."""
    settings = _settings(request)
    await enforce_user_limit(CLOSE_LIMITER, settings.support.close_limit, principal.user_id)
    ticket = await support.close_own_ticket(session, principal.user_id, ticket_id, now=_now())
    await session.commit()
    return ticket_out(ticket)


router.include_router(_help_routes)
router.include_router(_support_routes)
