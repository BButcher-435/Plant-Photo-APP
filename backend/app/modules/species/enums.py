"""Enumerations of the species encyclopedia module."""

from __future__ import annotations

from enum import StrEnum


class EntityKind(StrEnum):
    """Nature of the subjects of a taxon category.

    Only ``biological`` subjects have a Linnaean taxonomy; rocks and landforms
    are encyclopedia entries without one.
    """

    BIOLOGICAL = "biological"
    GEOLOGICAL = "geological"
    LANDFORM = "landform"


class TaxonRank(StrEnum):
    KINGDOM = "kingdom"
    PHYLUM = "phylum"
    CLASS = "class"
    ORDER = "order"
    FAMILY = "family"
    GENUS = "genus"
    SPECIES = "species"
    SUBSPECIES = "subspecies"
    VARIETY = "variety"
    FORM = "form"


class IucnStatus(StrEnum):
    """IUCN Red List category, stored as the official two-letter code.

    ``VU``, ``EN`` and ``CR`` (threatened) make a species location-sensitive.
    """

    NOT_EVALUATED = "NE"
    DATA_DEFICIENT = "DD"
    LEAST_CONCERN = "LC"
    NEAR_THREATENED = "NT"
    VULNERABLE = "VU"
    ENDANGERED = "EN"
    CRITICALLY_ENDANGERED = "CR"
    EXTINCT_IN_THE_WILD = "EW"
    EXTINCT = "EX"
