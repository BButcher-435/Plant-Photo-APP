"""``violated_constraint``: the constraint an integrity error names, wherever the driver put it."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.db import violated_constraint


class _DriverError(Exception):
    """Stands in for asyncpg's ``UniqueViolationError`` (only ``constraint_name`` matters)."""

    def __init__(self, constraint_name: str | None) -> None:
        super().__init__("duplicate key value violates unique constraint")
        self.constraint_name = constraint_name


def _integrity_error(orig: BaseException) -> IntegrityError:
    return IntegrityError("INSERT INTO users ...", {}, orig)


def test_a_name_on_the_driver_error_itself_is_found() -> None:
    assert violated_constraint(_integrity_error(_DriverError("uq_users_email"))) == (
        "uq_users_email"
    )


def test_a_name_on_the_cause_of_the_adapter_error_is_found() -> None:
    adapter_error = RuntimeError("adapter")
    adapter_error.__cause__ = _DriverError("uq_users_email")

    assert violated_constraint(_integrity_error(adapter_error)) == "uq_users_email"


def test_a_name_on_the_context_of_the_adapter_error_is_found() -> None:
    # A driver that raises its own error while handling the database's
    # (implicit chaining) leaves it on __context__ only.
    adapter_error = RuntimeError("adapter")
    adapter_error.__context__ = _DriverError("uq_user_profiles_username")

    assert violated_constraint(_integrity_error(adapter_error)) == "uq_user_profiles_username"


def test_the_nearest_named_error_wins_and_causes_come_before_contexts() -> None:
    adapter_error = RuntimeError("adapter")
    adapter_error.__cause__ = _DriverError("uq_observations_media_id")
    adapter_error.__context__ = _DriverError("uq_users_email")
    wrapper = RuntimeError("wrapper")
    wrapper.__cause__ = adapter_error
    wrapper.__context__ = _DriverError("uq_species_scientific_name")

    assert violated_constraint(_integrity_error(adapter_error)) == "uq_observations_media_id"
    assert violated_constraint(_integrity_error(wrapper)) == "uq_species_scientific_name"


@pytest.mark.parametrize("orig", [RuntimeError("no name"), _DriverError(None), _DriverError("")])
def test_errors_without_a_constraint_name_give_none(orig: BaseException) -> None:
    assert violated_constraint(_integrity_error(orig)) is None


def test_a_cyclic_chain_terminates() -> None:
    first = RuntimeError("first")
    second = RuntimeError("second")
    first.__cause__ = second
    second.__cause__ = first
    second.__context__ = first

    assert violated_constraint(_integrity_error(first)) is None
