"""
Route Risk Model v1 — rule-based scoring from live geopolitical + weather data.

Why rule-based for v1?
  We don't yet have labelled training data (route → outcome). Rule-based scoring
  lets us ship a genuinely useful model on day 1 using the data we're already
  ingesting, and it produces human-readable explanations ("armed conflict 150km
  from route"). Once we collect prediction histories we can train a supervised
  model on top of these features.

Scoring formula (per waypoint):
  event_contribution = severity × recency_weight × proximity_weight
    recency_weight  = max(0, 1 - age_days / DECAY_DAYS)   [linear decay over 7d]
    proximity_weight = max(0, 1 - distance_km / RADIUS_KM) [linear decay to edge]

  waypoint_score = min(1.0, sum of top-3 event contributions)
  route_score    = weighted average (0.6 × max_waypoint + 0.4 × mean_waypoint)

Risk levels:
  [0.0, 0.25)  → low
  [0.25, 0.50) → medium
  [0.50, 0.75) → high
  [0.75, 1.0]  → critical
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Any

from ml.features.geo import Point, haversine_km, km_to_degrees

# ── Configuration ─────────────────────────────────────────────────────────────

# Search radius around each waypoint for geopolitical events
GEO_EVENT_RADIUS_KM = 300.0
# Search radius for weather events (tighter — weather is more localised)
WEATHER_RADIUS_KM = 100.0
# Recency decay window in days
DECAY_DAYS = 7
# Severe weather thresholds
WIND_SEVERE_KMH = 60.0      # >60 km/h = severe
WIND_VERY_SEVERE_KMH = 90.0 # >90 km/h = very severe


@dataclass
class RiskFactor:
    """A single contributing factor to route risk."""
    factor_type: str          # "conflict", "humanitarian", "weather"
    description: str
    severity: float           # 0.0 – 1.0
    contribution: float       # weighted contribution to route score
    latitude: float | None = None
    longitude: float | None = None
    source: str = ""


@dataclass
class RouteRiskResult:
    """Output of the route risk model."""
    risk_score: float                     # 0.0 – 1.0
    risk_level: str                       # low / medium / high / critical
    confidence: float                     # 0.0 – 1.0 (data quality proxy)
    factors: list[RiskFactor] = field(default_factory=list)
    waypoints_scored: int = 0
    route_length_km: float = 0.0
    events_found: int = 0
    recommendation: str = ""
    scored_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "risk_score": round(self.risk_score, 3),
            "risk_level": self.risk_level,
            "confidence": round(self.confidence, 2),
            "factors": [
                {
                    "type": f.factor_type,
                    "description": f.description,
                    "severity": round(f.severity, 3),
                    "contribution": round(f.contribution, 3),
                    "latitude": f.latitude,
                    "longitude": f.longitude,
                    "source": f.source,
                }
                for f in self.factors
            ],
            "waypoints_scored": self.waypoints_scored,
            "route_length_km": round(self.route_length_km, 1),
            "events_found": self.events_found,
            "recommendation": self.recommendation,
            "scored_at": self.scored_at,
        }


def _recency_weight(event_ts: datetime, now: datetime) -> float:
    """Linear decay from 1.0 at t=now to 0.0 at t=now-DECAY_DAYS."""
    age_days = (now - event_ts).total_seconds() / 86_400
    return max(0.0, 1.0 - age_days / DECAY_DAYS)


def _proximity_weight(distance_km: float, radius_km: float) -> float:
    """Linear decay from 1.0 at distance=0 to 0.0 at distance=radius."""
    return max(0.0, 1.0 - distance_km / radius_km)


def _risk_level(score: float) -> str:
    if score < 0.25:
        return "low"
    if score < 0.50:
        return "medium"
    if score < 0.75:
        return "high"
    return "critical"


def _recommendation(score: float, factors: list[RiskFactor]) -> str:
    if score < 0.25:
        return "Route appears safe. Proceed with standard precautions."
    if score < 0.50:
        return "Elevated risk detected. Monitor situation and maintain alternative routing plan."

    # High or critical — suggest specific mitigation
    has_conflict = any(f.factor_type == "conflict" for f in factors)
    has_weather = any(f.factor_type == "weather" for f in factors)

    parts: list[str] = []
    if has_conflict:
        parts.append("conflict zones en route")
    if has_weather:
        parts.append("severe weather along route")

    reason = " and ".join(parts) if parts else "elevated risk factors"
    if score >= 0.75:
        return f"CRITICAL: {reason.capitalize()}. Strongly consider alternate routing or delay."
    return f"HIGH RISK: {reason.capitalize()}. Consider alternate routing or additional insurance."


class RouteRiskModel:
    """
    Scores the risk of a maritime route given real-time geopolitical and
    weather data from TimescaleDB.

    Usage:
        model = RouteRiskModel(db_session)
        result = await model.score(origin, dest, waypoints)
    """

    def __init__(self, db: Any) -> None:
        """
        Args:
            db: SQLAlchemy AsyncSession
        """
        self._db = db

    async def score(
        self,
        origin: Point,
        dest: Point,
        waypoints: list[Point],
    ) -> RouteRiskResult:
        """
        Score the full route.

        Args:
            origin:    departure point
            dest:      arrival point
            waypoints: interpolated route points (including origin/dest)

        Returns:
            RouteRiskResult with risk_score, risk_level, factors, etc.
        """
        from sqlalchemy import text

        now = datetime.now(timezone.utc)
        route_length_km = sum(
            haversine_km(waypoints[i], waypoints[i + 1])
            for i in range(len(waypoints) - 1)
        )

        all_factors: list[RiskFactor] = []
        waypoint_scores: list[float] = []
        total_events = 0

        for wp in waypoints:
            wp_factors = await self._score_waypoint(wp, now, text)
            total_events += len(wp_factors)
            all_factors.extend(wp_factors)

            # Waypoint score = min(1.0, sum of top-3 contributions)
            top3 = sorted(wp_factors, key=lambda f: f.contribution, reverse=True)[:3]
            wp_score = min(1.0, sum(f.contribution for f in top3))
            waypoint_scores.append(wp_score)

        # Route score: weighted blend of max and mean waypoint scores
        if waypoint_scores:
            max_score = max(waypoint_scores)
            mean_score = sum(waypoint_scores) / len(waypoint_scores)
            route_score = 0.6 * max_score + 0.4 * mean_score
        else:
            route_score = 0.0

        # Deduplicate factors — keep highest-contribution per unique description
        seen: dict[str, RiskFactor] = {}
        for f in all_factors:
            key = f.description[:80]
            if key not in seen or f.contribution > seen[key].contribution:
                seen[key] = f
        top_factors = sorted(seen.values(), key=lambda f: f.contribution, reverse=True)[:8]

        # Confidence: higher when we have more data
        confidence = min(1.0, 0.5 + (total_events / 20) * 0.5) if total_events > 0 else 0.4

        result = RouteRiskResult(
            risk_score=round(route_score, 3),
            risk_level=_risk_level(route_score),
            confidence=round(confidence, 2),
            factors=top_factors,
            waypoints_scored=len(waypoints),
            route_length_km=round(route_length_km, 1),
            events_found=total_events,
            scored_at=now.isoformat(),
        )
        result.recommendation = _recommendation(route_score, top_factors)
        return result

    async def _score_waypoint(
        self,
        wp: Point,
        now: datetime,
        text: Any,
    ) -> list[RiskFactor]:
        """Query DB for geopolitical and weather events near this waypoint."""
        factors: list[RiskFactor] = []

        # ── Geopolitical events ───────────────────────────────────────────────
        radius_deg = km_to_degrees(GEO_EVENT_RADIUS_KM)
        cutoff = now - timedelta(days=DECAY_DAYS)

        geo_rows = (await self._db.execute(text("""
            SELECT event_type, title, severity, latitude, longitude, timestamp, source
            FROM geopolitical_events
            WHERE latitude BETWEEN :lat_min AND :lat_max
              AND longitude BETWEEN :lon_min AND :lon_max
              AND timestamp > :cutoff
              AND latitude IS NOT NULL
              AND longitude IS NOT NULL
            ORDER BY severity DESC NULLS LAST
            LIMIT 20
        """), {
            "lat_min": wp.lat - radius_deg,
            "lat_max": wp.lat + radius_deg,
            "lon_min": wp.lon - radius_deg,
            "lon_max": wp.lon + radius_deg,
            "cutoff": cutoff,
        })).fetchall()

        for row in geo_rows:
            m = row._mapping
            ev_lat, ev_lon = m["latitude"], m["longitude"]
            dist = haversine_km(wp, Point(ev_lat, ev_lon))
            if dist > GEO_EVENT_RADIUS_KM:
                continue  # bounding box can include false positives

            sev = float(m["severity"] or 0.3)  # default moderate if null
            rec = _recency_weight(m["timestamp"].replace(tzinfo=timezone.utc)
                                   if m["timestamp"].tzinfo is None
                                   else m["timestamp"], now)
            prox = _proximity_weight(dist, GEO_EVENT_RADIUS_KM)
            contrib = sev * rec * prox

            if contrib < 0.01:
                continue

            ev_type = m["event_type"] or "event"
            factors.append(RiskFactor(
                factor_type="conflict" if "conflict" in ev_type.lower() else "humanitarian",
                description=str(m["title"])[:120],
                severity=sev,
                contribution=contrib,
                latitude=ev_lat,
                longitude=ev_lon,
                source=str(m["source"]),
            ))

        # ── Weather events ────────────────────────────────────────────────────
        w_radius_deg = km_to_degrees(WEATHER_RADIUS_KM)
        weather_rows = (await self._db.execute(text("""
            SELECT latitude, longitude, wind_speed_kmh, timestamp
            FROM weather_snapshots
            WHERE latitude BETWEEN :lat_min AND :lat_max
              AND longitude BETWEEN :lon_min AND :lon_max
              AND timestamp > NOW() - INTERVAL '6 hours'
            ORDER BY timestamp DESC
            LIMIT 10
        """), {
            "lat_min": wp.lat - w_radius_deg,
            "lat_max": wp.lat + w_radius_deg,
            "lon_min": wp.lon - w_radius_deg,
            "lon_max": wp.lon + w_radius_deg,
        })).fetchall()

        for row in weather_rows:
            m = row._mapping
            wind = float(m["wind_speed_kmh"] or 0)
            if wind < WIND_SEVERE_KMH:
                continue

            dist = haversine_km(wp, Point(m["latitude"], m["longitude"]))
            if dist > WEATHER_RADIUS_KM:
                continue

            sev = min(1.0, (wind - WIND_SEVERE_KMH) / (WIND_VERY_SEVERE_KMH - WIND_SEVERE_KMH))
            prox = _proximity_weight(dist, WEATHER_RADIUS_KM)
            contrib = sev * prox

            if contrib < 0.05:
                continue

            factors.append(RiskFactor(
                factor_type="weather",
                description=f"Wind {wind:.0f} km/h near route",
                severity=sev,
                contribution=contrib,
                latitude=float(m["latitude"]),
                longitude=float(m["longitude"]),
                source="openmeteo",
            ))

        return factors
