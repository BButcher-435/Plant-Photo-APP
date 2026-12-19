"""Response bodies of the map API.

Every model is a :class:`~app.core.schemas.PublicSchema`. Locations are
public representations only: heatmap and cluster cells with their centres
and counts, the public point of a non-sensitive public observation, and the
observation location rule of
:class:`~app.modules.observations.schemas.ObservationLocationOut`. Species
and photos reuse the observation schemas (``ObservationSpeciesOut``,
``ObservationMediaOut``). H3 cells are lowercase hex strings.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from app.core.schemas import PublicSchema
from app.modules.observations.schemas import (
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationSpeciesOut,
)


class CellCenterOut(PublicSchema):
    """The centre of an H3 cell."""

    latitude: float
    longitude: float


class HeatmapCellOut(PublicSchema):
    """Verified observations counted in one H3 cell."""

    h3: str
    count: int
    center: CellCenterOut


class HeatmapOut(PublicSchema):
    """The heatmap of a viewport at ``resolution`` (cells without observations omitted)."""

    resolution: int
    cells: list[HeatmapCellOut]
    max_count: int


class MapPointOut(PublicSchema):
    """A verified, public observation of a non-sensitive species at its public point.

    ``location_visibility`` tells how the point was published: ``exact`` (the
    observer's point) or ``generalized`` (the centre of the H3 cell ``cell``,
    lowercase hex; ``null`` for exact points). The cell adds nothing to what
    the point shows; clients use it to draw a generalized point as an area.
    Hidden locations are never map points.
    """

    observation_id: uuid.UUID
    species: ObservationSpeciesOut
    latitude: float
    longitude: float
    location_visibility: Literal["exact", "generalized"]
    cell: str | None
    observed_at: AwareDatetime
    media: ObservationMediaOut


class MapClusterOut(PublicSchema):
    """``count`` points grouped in one H3 cell."""

    h3: str
    count: int
    center: CellCenterOut


class MapPointsOut(PublicSchema):
    mode: Literal["points"]
    points: list[MapPointOut]


class MapClustersOut(PublicSchema):
    mode: Literal["clusters"]
    clusters: list[MapClusterOut]


MapObservationsOut = Annotated[MapPointsOut | MapClustersOut, Field(discriminator="mode")]


class DiscoverableSpeciesOut(PublicSchema):
    """A species likely to be found here this season.

    ``in_habitat`` is ``null`` for location-sensitive species: their habitat
    is never consulted, they appear only through aggregated counts.
    """

    species: ObservationSpeciesOut
    score: float
    nearby_observations: int
    in_habitat: bool | None


class DiscoverableOut(PublicSchema):
    month: int
    items: list[DiscoverableSpeciesOut]


class MapUserOut(PublicSchema):
    """A public user object."""

    id: uuid.UUID
    username: str
    display_name: str | None
    avatar_url: str | None


class RecentObservationOut(PublicSchema):
    """A recently verified observation nearby.

    ``user`` is ``null`` for non-active or anonymised accounts and for users
    in a block relation with the viewer.
    """

    observation_id: uuid.UUID
    user: MapUserOut | None
    species: ObservationSpeciesOut
    category_code: str | None
    observed_at: AwareDatetime
    verified_at: AwareDatetime | None
    location: ObservationLocationOut
    media: ObservationMediaOut


class RecentObservationsOut(PublicSchema):
    items: list[RecentObservationOut]
