"""Base classes of the API's request and response schemas.

Privacy guard (FOG-6, KVKK)
---------------------------
Every response model inherits :class:`PublicSchema`. Creating a subclass
fails with :class:`TypeError` when

* a field name, alias or computed field equals the name of a sensitive
  column (:data:`app.core.orm.SENSITIVE_COLUMN_NAMES`: ``raw_location``,
  ``altitude_m``, ``exif``), or
* a field's annotation contains a geometry type (a geoalchemy2 element or SQL
  type, or a shapely geometry), so a raw PostGIS value can never be
  serialised, whatever its name.

Plain ``BaseModel`` classes nested in a response model are checked the same
way. The guard is structural and complements the ORM's
deferred-with-raiseload sensitive columns and the OpenAPI test
(``tests/integration/api/test_openapi_privacy.py``), which checks every
route under ``settings.api_prefix``.

Request bodies are separate models (:class:`RequestSchema`, unknown fields
rejected) and are never reused as response models: a create body may
legitimately carry ``altitude_m``.
"""

from __future__ import annotations

import typing
from collections.abc import Iterator
from typing import Any

from geoalchemy2.elements import _SpatialElement
from geoalchemy2.types import _GISType
from pydantic import AliasChoices, AliasPath, BaseModel, ConfigDict
from pydantic.fields import FieldInfo
from shapely.geometry.base import BaseGeometry

from app.core.orm import SENSITIVE_COLUMN_NAMES

# Value and SQL types that carry geometry. Annotations containing any of them
# (also nested in unions, containers or Annotated) are rejected.
GEOMETRY_TYPES: tuple[type, ...] = (_SpatialElement, _GISType, BaseGeometry)

# ``type X = ...`` aliases (Python 3.12+) are unwrapped to their value.
_TYPE_ALIAS_TYPE: Any = getattr(typing, "TypeAliasType", None)


def _alias_names(field: FieldInfo) -> Iterator[str]:
    """Every name under which ``field`` is read or written."""
    if field.alias:
        yield field.alias
    if field.serialization_alias:
        yield field.serialization_alias
    validation_alias = field.validation_alias
    aliases = (
        validation_alias.choices
        if isinstance(validation_alias, AliasChoices)
        else [validation_alias]
    )
    for alias in aliases:
        if isinstance(alias, str):
            yield alias
        elif isinstance(alias, AliasPath):
            yield from (part for part in alias.path if isinstance(part, str))


def _sensitive_names(model: type[BaseModel]) -> list[str]:
    found: list[str] = []
    for name, field in model.model_fields.items():
        found.extend(
            candidate
            for candidate in (name, *_alias_names(field))
            if candidate in SENSITIVE_COLUMN_NAMES
        )
    for name, computed in model.model_computed_fields.items():
        found.extend(
            candidate
            for candidate in (name, computed.alias)
            if candidate is not None and candidate in SENSITIVE_COLUMN_NAMES
        )
    return found


def _annotation_types(annotation: Any) -> Iterator[Any]:
    """``annotation`` and every type nested in it (unions, generics, Annotated)."""
    yield annotation
    if _TYPE_ALIAS_TYPE is not None and isinstance(annotation, _TYPE_ALIAS_TYPE):
        yield from _annotation_types(annotation.__value__)
        return
    for argument in typing.get_args(annotation):
        if isinstance(argument, list):  # Callable[[...], R]
            for item in argument:
                yield from _annotation_types(item)
        else:
            yield from _annotation_types(argument)


def _is_geometry_type(candidate: Any) -> bool:
    origin = typing.get_origin(candidate) or candidate
    return isinstance(origin, type) and issubclass(origin, GEOMETRY_TYPES)


def _privacy_violations(model: type[BaseModel], seen: set[type[BaseModel]]) -> list[str]:
    """Sensitive names and geometry annotations of ``model`` and nested plain models."""
    if model in seen:
        return []
    seen.add(model)
    problems = [f"{model.__qualname__}.{name}" for name in sorted(set(_sensitive_names(model)))]
    annotations = [field.annotation for field in model.model_fields.values()]
    annotations.extend(computed.return_type for computed in model.model_computed_fields.values())
    for annotation in annotations:
        for candidate in _annotation_types(annotation):
            if _is_geometry_type(candidate):
                problems.append(f"{model.__qualname__}: geometry type {candidate!r}")
            elif (
                isinstance(candidate, type)
                and issubclass(candidate, BaseModel)
                and not issubclass(candidate, PublicSchema)
            ):
                # PublicSchema subclasses were checked when they were created.
                problems.extend(_privacy_violations(candidate, seen))
    return problems


class PublicSchema(BaseModel):
    """Base class of every API response model (see the module docstring).

    Built from ORM objects or service dataclasses (``from_attributes``);
    serialised fields are exactly the declared ones, so adding a column to a
    model never adds it to a response.
    """

    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        super().__pydantic_init_subclass__(**kwargs)
        names = _sensitive_names(cls)
        if names:
            msg = (
                f"{cls.__qualname__} declares sensitive field(s) {sorted(set(names))}; "
                "raw location, altitude and EXIF never reach a client"
            )
            raise TypeError(msg)

    @classmethod
    def __pydantic_on_complete__(cls) -> None:
        # Runs once every annotation is resolved: at class creation, or on the
        # rebuild that resolves forward references.
        super().__pydantic_on_complete__()
        problems = _privacy_violations(cls, set())
        if problems:
            msg = f"{cls.__qualname__} exposes location-revealing data: {'; '.join(problems)}"
            raise TypeError(msg)


class RequestSchema(BaseModel):
    """Base class of request bodies: unknown fields are a 422, never ignored."""

    model_config = ConfigDict(extra="forbid")
