"""The settings service's default matches the ``user_settings`` model."""

from __future__ import annotations

from app.core.enums import LocationVisibility
from app.modules.settings.models import UserSettings
from app.modules.settings.service import DEFAULT_LOCATION_PRECISION


def test_the_default_location_precision_is_the_column_default() -> None:
    column = UserSettings.__table__.c.location_precision
    assert column.default is not None
    assert getattr(column.default, "arg", None) is DEFAULT_LOCATION_PRECISION
    assert column.server_default is not None
    assert getattr(column.server_default, "arg", None) == DEFAULT_LOCATION_PRECISION.value


def test_the_default_location_precision_is_exact() -> None:
    assert DEFAULT_LOCATION_PRECISION is LocationVisibility.EXACT
