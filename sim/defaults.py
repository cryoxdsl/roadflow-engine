"""Default OSM enrichment values for missing attributes."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HighwayDefault:
    speed_kph: float
    lanes: int


CAPACITY_PER_LANE_VPH: int = 900

HIGHWAY_DEFAULTS: dict[str, HighwayDefault] = {
    "motorway": HighwayDefault(speed_kph=100.0, lanes=2),
    "trunk": HighwayDefault(speed_kph=80.0, lanes=2),
    "primary": HighwayDefault(speed_kph=60.0, lanes=2),
    "secondary": HighwayDefault(speed_kph=50.0, lanes=1),
    "tertiary": HighwayDefault(speed_kph=40.0, lanes=1),
    "residential": HighwayDefault(speed_kph=30.0, lanes=1),
    "service": HighwayDefault(speed_kph=20.0, lanes=1),
}


def edge_defaults(highway: str) -> tuple[float, int, int]:
    base = HIGHWAY_DEFAULTS.get(highway, HighwayDefault(speed_kph=30.0, lanes=1))
    return (base.speed_kph, base.lanes, base.lanes * CAPACITY_PER_LANE_VPH)
