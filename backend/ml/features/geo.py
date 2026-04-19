"""
Geospatial helper functions — no external dependencies, pure Python.

Used by the risk and ETA models to:
  - Compute great-circle distance between two points (haversine)
  - Interpolate waypoints along a great-circle route
  - Convert km distance to approximate degree bounds for DB queries
"""
from __future__ import annotations

import math
from dataclasses import dataclass

EARTH_RADIUS_KM = 6_371.0


@dataclass(frozen=True)
class Point:
    lat: float
    lon: float

    def __repr__(self) -> str:
        return f"Point({self.lat:.4f}, {self.lon:.4f})"


def haversine_km(p1: Point, p2: Point) -> float:
    """
    Return the great-circle distance between two points in kilometres.

    Uses the haversine formula — accurate to within ~0.5% for distances
    under 10,000 km (sufficient for route scoring at our resolution).
    """
    lat1, lon1 = math.radians(p1.lat), math.radians(p1.lon)
    lat2, lon2 = math.radians(p2.lat), math.radians(p2.lon)

    dlat = lat2 - lat1
    dlon = lon2 - lon1

    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def interpolate_waypoints(origin: Point, dest: Point, n: int = 10) -> list[Point]:
    """
    Return *n* evenly-spaced waypoints along the great-circle route from
    origin to dest, including both endpoints.

    Used to sample the route for risk events — more waypoints = finer
    granularity but more DB queries. 10 is a good balance for most routes.
    """
    if n < 2:
        return [origin, dest]

    waypoints: list[Point] = []
    for i in range(n):
        t = i / (n - 1)
        lat = origin.lat + t * (dest.lat - origin.lat)
        lon = origin.lon + t * (dest.lon - origin.lon)
        waypoints.append(Point(lat=lat, lon=lon))

    return waypoints


def km_to_degrees(km: float) -> float:
    """
    Approximate conversion from kilometres to degrees of latitude/longitude.

    Uses 1° ≈ 111 km. Accurate enough for bounding-box DB queries where
    we just want a rough search radius — the haversine filter applied
    afterwards removes out-of-radius candidates.
    """
    return km / 111.0


def bearing_degrees(p1: Point, p2: Point) -> float:
    """Return the initial bearing (0–360°) from p1 to p2."""
    lat1 = math.radians(p1.lat)
    lat2 = math.radians(p2.lat)
    dlon = math.radians(p2.lon - p1.lon)

    x = math.sin(dlon) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    return (math.degrees(math.atan2(x, y)) + 360) % 360
