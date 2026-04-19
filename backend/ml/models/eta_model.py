"""
ETA Model v1 — deterministic estimation from great-circle distance and speed.

Why deterministic for v1?
  We don't yet have labelled arrival data to train a regression model.
  A physics-based estimate (distance / speed ± weather penalty) is accurate
  enough for a cargo vessel planner and gives a sensible baseline to compare
  future ML predictions against.

v2 will use Prophet for time-series forecasting once we accumulate 30+ days
of vessel position history and can fit actual route completion times.

Speed heuristics (when no vessel speed provided):
  Container ship:  14–18 knots → default 15 knots
  Bulk carrier:    11–14 knots → default 12 knots
  Tanker:          12–15 knots → default 13 knots
  General cargo:   10–13 knots → default 11 knots
  Unknown:         12 knots (ocean-going freight average)

Weather penalty:
  Applies when risk_score is provided — high-risk routes have adverse weather
  that slows vessels:
    risk < 0.25:  no penalty
    risk 0.25–0.5: +10% ETA
    risk 0.5–0.75: +20% ETA
    risk ≥ 0.75:  +35% ETA
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from ml.features.geo import Point, haversine_km

KNOTS_TO_KMH = 1.852  # 1 knot = 1.852 km/h

# Default speed by vessel type (knots)
_DEFAULT_SPEEDS: dict[str, float] = {
    "container":  15.0,
    "bulk":       12.0,
    "tanker":     13.0,
    "cargo":      11.0,
    "ro-ro":      14.0,
    "passenger":  18.0,
    "fishing":     8.0,
}
_FALLBACK_SPEED_KNOTS = 12.0

# Weather penalty multipliers by risk score band
_WEATHER_PENALTIES = [
    (0.75, 1.35),
    (0.50, 1.20),
    (0.25, 1.10),
    (0.0,  1.00),
]


@dataclass
class ETAResult:
    """Output of the ETA model."""
    distance_km: float
    speed_knots: float
    base_hours: float           # ETA without weather penalty
    estimated_hours: float      # ETA with weather penalty applied
    estimated_hours_min: float  # Lower bound (optimistic)
    estimated_hours_max: float  # Upper bound (pessimistic)
    weather_penalty_pct: float  # % added due to weather/risk
    vessel_type_used: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "distance_km": round(self.distance_km, 1),
            "speed_knots": round(self.speed_knots, 1),
            "estimated_hours": round(self.estimated_hours, 1),
            "estimated_hours_min": round(self.estimated_hours_min, 1),
            "estimated_hours_max": round(self.estimated_hours_max, 1),
            "weather_penalty_pct": round(self.weather_penalty_pct, 1),
            "vessel_type_used": self.vessel_type_used,
        }


def estimate_eta(
    origin: Point,
    dest: Point,
    vessel_type: str | None = None,
    speed_knots: float | None = None,
    risk_score: float | None = None,
) -> ETAResult:
    """
    Estimate the ETA (in hours) for a voyage from origin to dest.

    Args:
        origin:       departure point
        dest:         arrival point
        vessel_type:  optional vessel category (container, bulk, tanker, …)
        speed_knots:  override speed; if omitted, uses vessel_type heuristic
        risk_score:   0–1 route risk score (adds weather penalty to ETA)

    Returns:
        ETAResult with central estimate and uncertainty band
    """
    distance_km = haversine_km(origin, dest)

    # Resolve speed
    if speed_knots is not None and speed_knots > 0:
        resolved_speed = speed_knots
        type_used = "provided"
    else:
        vtype = (vessel_type or "").lower()
        # Try exact match, then prefix match
        resolved_speed = next(
            (spd for key, spd in _DEFAULT_SPEEDS.items() if key in vtype),
            _FALLBACK_SPEED_KNOTS,
        )
        type_used = vessel_type or "unknown"

    speed_kmh = resolved_speed * KNOTS_TO_KMH
    base_hours = distance_km / speed_kmh

    # Weather penalty
    penalty = 1.0
    if risk_score is not None:
        for threshold, mult in _WEATHER_PENALTIES:
            if risk_score >= threshold:
                penalty = mult
                break

    estimated_hours = base_hours * penalty
    weather_penalty_pct = (penalty - 1.0) * 100

    # Uncertainty band: ±15% on base, wider on high-risk routes
    uncertainty = 0.15 + (0.10 if risk_score and risk_score > 0.5 else 0.0)
    estimated_min = estimated_hours * (1 - uncertainty)
    estimated_max = estimated_hours * (1 + uncertainty)

    return ETAResult(
        distance_km=distance_km,
        speed_knots=resolved_speed,
        base_hours=base_hours,
        estimated_hours=estimated_hours,
        estimated_hours_min=estimated_min,
        estimated_hours_max=estimated_max,
        weather_penalty_pct=weather_penalty_pct,
        vessel_type_used=type_used,
    )
