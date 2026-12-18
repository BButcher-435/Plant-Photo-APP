"""Badge rule plugins for the registry tests (named by import path in ``badges.rule_plugins``).

``SpeciesInCategoriesRule`` is a well-formed plugin (a new kind of badge with
no change to existing code); ``ConfiguredRule`` is built with
``from_settings``; the others are deliberately broken in one way each.
"""

from __future__ import annotations

from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings
from app.modules.badges.rules import (
    CONTEST_FINALIZED,
    OBSERVATION_VERIFIED,
    ONE_OFF,
    AwardDecision,
    BadgeFacts,
)


class CategoriesParams(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    categories: int = Field(ge=1)


class SpeciesInCategoriesRule:
    """Awarded once the user found verified species in ``categories`` categories."""

    rule_type: ClassVar[str] = "species_in_categories"
    triggers: ClassVar[frozenset[str]] = frozenset({OBSERVATION_VERIFIED})
    params_model: ClassVar[type[BaseModel]] = CategoriesParams

    def evaluate(
        self, params: BaseModel, facts: BadgeFacts, *, repeatable: bool
    ) -> list[AwardDecision]:
        assert isinstance(params, CategoriesParams)
        if facts.stats is None:
            return []
        found = sum(1 for count in facts.stats.unique_species_by_category.values() if count)
        return [ONE_OFF] if found >= params.categories else []


class EmptyParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConfiguredRule:
    """Built with ``from_settings``: remembers a value of the settings it got."""

    rule_type: ClassVar[str] = "configured"
    triggers: ClassVar[frozenset[str]] = frozenset({CONTEST_FINALIZED})
    params_model: ClassVar[type[BaseModel]] = EmptyParams

    def __init__(self, winners_count: int) -> None:
        self.winners_count = winners_count

    @classmethod
    def from_settings(cls, settings: Settings) -> ConfiguredRule:
        return cls(settings.contests.winners_count)

    def evaluate(
        self, params: BaseModel, facts: BadgeFacts, *, repeatable: bool
    ) -> list[AwardDecision]:
        return []


class DuplicateTypeRule(SpeciesInCategoriesRule):
    """Claims a built-in rule type."""

    rule_type: ClassVar[str] = "unique_species_count"


class ForeignTriggerRule(SpeciesInCategoriesRule):
    """Triggered by an event the badges consumer never receives."""

    rule_type: ClassVar[str] = "on_deletion"
    triggers: ClassVar[frozenset[str]] = frozenset({"observation.deleted"})


class AsyncRule:
    """Evaluates asynchronously (rules must be pure and synchronous)."""

    rule_type: ClassVar[str] = "async_rule"
    triggers: ClassVar[frozenset[str]] = frozenset({OBSERVATION_VERIFIED})
    params_model: ClassVar[type[BaseModel]] = EmptyParams

    async def evaluate(
        self, params: BaseModel, facts: BadgeFacts, *, repeatable: bool
    ) -> list[AwardDecision]:
        return []


class NotARule:
    """No rule attributes at all."""
