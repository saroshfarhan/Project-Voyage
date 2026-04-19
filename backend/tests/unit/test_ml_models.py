"""
Unit tests for the ML model layer — no DB, no network, no MLflow.

Tests cover:
  - Geo helper functions (haversine, waypoints, bearing)
  - ETA model (deterministic math — easy to assert exactly)
  - Route risk model scoring logic (mocked DB rows)

Pattern:
  Pure functions (geo, eta) → test directly.
  RouteRiskModel → mock the SQLAlchemy session so tests are instant and
  don't need a real DB.
"""
import pytest
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock

from ml.features.geo import Point, haversine_km, interpolate_waypoints, km_to_degrees, bearing_degrees
from ml.models.eta_model import estimate_eta
from ml.models.route_risk import RouteRiskModel, _risk_level, _recency_weight, _proximity_weight


# ── Geo helpers ───────────────────────────────────────────────────────────────

class TestHaversine:
    def test_same_point_is_zero(self):
        p = Point(lat=1.26, lon=103.82)
        assert haversine_km(p, p) == pytest.approx(0.0, abs=1e-6)

    def test_london_to_paris(self):
        london = Point(lat=51.5, lon=-0.12)
        paris  = Point(lat=48.85, lon=2.35)
        dist   = haversine_km(london, paris)
        # Known distance ~340 km
        assert 330 < dist < 350

    def test_singapore_to_dubai(self):
        sgp = Point(lat=1.29, lon=103.85)
        dxb = Point(lat=25.20, lon=55.27)
        dist = haversine_km(sgp, dxb)
        # Known ~5,800 km
        assert 5_600 < dist < 6_000

    def test_symmetrical(self):
        a = Point(lat=10.0, lon=20.0)
        b = Point(lat=30.0, lon=40.0)
        assert haversine_km(a, b) == pytest.approx(haversine_km(b, a))


class TestInterpolateWaypoints:
    def test_returns_n_points(self):
        origin = Point(0.0, 0.0)
        dest   = Point(10.0, 10.0)
        wps    = interpolate_waypoints(origin, dest, n=5)
        assert len(wps) == 5

    def test_first_and_last_match_origin_dest(self):
        origin = Point(lat=1.0, lon=2.0)
        dest   = Point(lat=5.0, lon=8.0)
        wps    = interpolate_waypoints(origin, dest, n=7)
        assert wps[0] == origin
        assert wps[-1] == dest

    def test_midpoint_is_halfway(self):
        origin = Point(lat=0.0, lon=0.0)
        dest   = Point(lat=10.0, lon=10.0)
        wps    = interpolate_waypoints(origin, dest, n=3)
        mid    = wps[1]
        assert mid.lat == pytest.approx(5.0)
        assert mid.lon == pytest.approx(5.0)

    def test_minimum_two_points(self):
        wps = interpolate_waypoints(Point(0, 0), Point(1, 1), n=1)
        assert len(wps) == 2  # clamped to at least 2


class TestKmToDegrees:
    def test_111_km_is_one_degree(self):
        assert km_to_degrees(111.0) == pytest.approx(1.0, abs=0.01)

    def test_zero_is_zero(self):
        assert km_to_degrees(0) == 0.0


class TestBearing:
    def test_north(self):
        south = Point(lat=0.0, lon=0.0)
        north = Point(lat=10.0, lon=0.0)
        assert bearing_degrees(south, north) == pytest.approx(0.0, abs=1.0)

    def test_east(self):
        west = Point(lat=0.0, lon=0.0)
        east = Point(lat=0.0, lon=10.0)
        assert bearing_degrees(west, east) == pytest.approx(90.0, abs=1.0)


# ── ETA model ─────────────────────────────────────────────────────────────────

class TestETAModel:
    def test_distance_sgp_to_dxb(self):
        sgp = Point(lat=1.29, lon=103.85)
        dxb = Point(lat=25.20, lon=55.27)
        result = estimate_eta(sgp, dxb)
        # ~5800 km at 12 knots (22.2 km/h) ≈ 261 hours
        assert 220 < result.estimated_hours < 300

    def test_container_ship_faster_than_tanker(self):
        origin = Point(lat=0.0, lon=0.0)
        dest   = Point(lat=10.0, lon=10.0)
        container = estimate_eta(origin, dest, vessel_type="container")
        tanker    = estimate_eta(origin, dest, vessel_type="tanker")
        assert container.estimated_hours < tanker.estimated_hours

    def test_speed_override_respected(self):
        origin = Point(lat=0.0, lon=0.0)
        dest   = Point(lat=5.0, lon=5.0)
        result = estimate_eta(origin, dest, speed_knots=20.0)
        assert result.speed_knots == 20.0
        assert result.vessel_type_used == "provided"

    def test_high_risk_adds_penalty(self):
        origin = Point(lat=0.0, lon=0.0)
        dest   = Point(lat=10.0, lon=10.0)
        low    = estimate_eta(origin, dest, risk_score=0.1)
        high   = estimate_eta(origin, dest, risk_score=0.9)
        assert high.estimated_hours > low.estimated_hours
        assert high.weather_penalty_pct > 0

    def test_no_penalty_for_low_risk(self):
        result = estimate_eta(Point(0, 0), Point(5, 5), risk_score=0.1)
        assert result.weather_penalty_pct == pytest.approx(0.0)

    def test_uncertainty_band_is_valid(self):
        result = estimate_eta(Point(0, 0), Point(10, 10))
        assert result.estimated_hours_min < result.estimated_hours
        assert result.estimated_hours < result.estimated_hours_max

    def test_same_point_gives_near_zero_eta(self):
        p = Point(lat=1.0, lon=1.0)
        result = estimate_eta(p, p)
        assert result.distance_km == pytest.approx(0.0, abs=0.01)
        assert result.estimated_hours == pytest.approx(0.0, abs=0.01)


# ── Risk model helpers ────────────────────────────────────────────────────────

class TestRiskHelpers:
    def test_risk_level_low(self):
        assert _risk_level(0.10) == "low"

    def test_risk_level_medium(self):
        assert _risk_level(0.30) == "medium"

    def test_risk_level_high(self):
        assert _risk_level(0.60) == "high"

    def test_risk_level_critical(self):
        assert _risk_level(0.80) == "critical"

    def test_recency_weight_now_is_one(self):
        now = datetime.now(timezone.utc)
        assert _recency_weight(now, now) == pytest.approx(1.0)

    def test_recency_weight_7_days_ago_is_zero(self):
        now    = datetime.now(timezone.utc)
        old    = now - timedelta(days=7)
        assert _recency_weight(old, now) == pytest.approx(0.0)

    def test_recency_weight_halfway_decays(self):
        now  = datetime.now(timezone.utc)
        half = now - timedelta(days=3.5)
        w    = _recency_weight(half, now)
        assert 0.45 < w < 0.55

    def test_proximity_weight_at_zero_distance(self):
        assert _proximity_weight(0, 300) == pytest.approx(1.0)

    def test_proximity_weight_at_radius_is_zero(self):
        assert _proximity_weight(300, 300) == pytest.approx(0.0)

    def test_proximity_weight_beyond_radius_is_clamped(self):
        assert _proximity_weight(500, 300) == 0.0


# ── RouteRiskModel (mocked DB) ────────────────────────────────────────────────

def _make_geo_row(
    event_type="conflict", title="Armed conflict", severity=0.8,
    lat=15.0, lon=42.0, source="hapi", days_ago=1
):
    """Return a MagicMock that looks like a SQLAlchemy Row."""
    ts = datetime.now(timezone.utc) - timedelta(days=days_ago)
    m = MagicMock()
    m._mapping = {
        "event_type": event_type,
        "title": title,
        "severity": severity,
        "latitude": lat,
        "longitude": lon,
        "timestamp": ts,
        "source": source,
    }
    return m


def _make_weather_row(lat=15.0, lon=42.0, wind_kmh=75.0):
    ts = datetime.now(timezone.utc) - timedelta(hours=1)
    m = MagicMock()
    m._mapping = {
        "latitude": lat,
        "longitude": lon,
        "wind_speed_kmh": wind_kmh,
        "timestamp": ts,
    }
    return m


def _mock_db(geo_rows=None, weather_rows=None):
    """Return an AsyncMock DB session with preset query results."""
    result = MagicMock()
    # First execute call returns geo events, second returns weather
    call_count = {"n": 0}

    async def execute(sql, params=None):
        r = MagicMock()
        if call_count["n"] % 2 == 0:
            r.fetchall.return_value = geo_rows or []
        else:
            r.fetchall.return_value = weather_rows or []
        call_count["n"] += 1
        return r

    db = AsyncMock()
    db.execute = execute
    return db


class TestRouteRiskModel:
    @pytest.mark.asyncio
    async def test_empty_db_returns_low_risk(self):
        db = _mock_db(geo_rows=[], weather_rows=[])
        model = RouteRiskModel(db)
        origin = Point(lat=0.0, lon=0.0)
        dest   = Point(lat=5.0, lon=5.0)
        wps    = interpolate_waypoints(origin, dest, n=3)
        result = await model.score(origin, dest, wps)
        assert result.risk_score == pytest.approx(0.0)
        assert result.risk_level == "low"
        assert result.factors == []

    @pytest.mark.asyncio
    async def test_nearby_severe_event_raises_score(self):
        """A high-severity event right on the route should push score above 0."""
        # Waypoint will be around (2.5, 2.5) — event at (2.6, 2.6) is very close
        geo_rows = [_make_geo_row(severity=0.9, lat=2.6, lon=2.6, days_ago=0)]
        db = _mock_db(geo_rows=geo_rows, weather_rows=[])
        model = RouteRiskModel(db)
        origin = Point(lat=0.0, lon=0.0)
        dest   = Point(lat=5.0, lon=5.0)
        wps    = interpolate_waypoints(origin, dest, n=3)
        result = await model.score(origin, dest, wps)
        assert result.risk_score > 0
        assert len(result.factors) > 0

    @pytest.mark.asyncio
    async def test_old_event_has_less_weight_than_new(self):
        """A 6-day-old event should contribute less than a fresh event of same severity."""
        fresh_rows = [_make_geo_row(severity=0.8, lat=2.6, lon=2.6, days_ago=0)]
        old_rows   = [_make_geo_row(severity=0.8, lat=2.6, lon=2.6, days_ago=6)]

        db_fresh = _mock_db(geo_rows=fresh_rows, weather_rows=[])
        db_old   = _mock_db(geo_rows=old_rows,   weather_rows=[])

        model_fresh = RouteRiskModel(db_fresh)
        model_old   = RouteRiskModel(db_old)
        origin = Point(lat=0.0, lon=0.0)
        dest   = Point(lat=5.0, lon=5.0)
        wps    = interpolate_waypoints(origin, dest, n=3)

        result_fresh = await model_fresh.score(origin, dest, wps)
        result_old   = await model_old.score(origin, dest, wps)
        assert result_fresh.risk_score > result_old.risk_score

    @pytest.mark.asyncio
    async def test_severe_weather_contributes_to_score(self):
        """Wind >60 km/h near route should show up as a weather factor."""
        weather_rows = [_make_weather_row(lat=2.6, lon=2.6, wind_kmh=80.0)]
        db = _mock_db(geo_rows=[], weather_rows=weather_rows)
        model = RouteRiskModel(db)
        origin = Point(lat=0.0, lon=0.0)
        dest   = Point(lat=5.0, lon=5.0)
        wps    = interpolate_waypoints(origin, dest, n=3)
        result = await model.score(origin, dest, wps)
        weather_factors = [f for f in result.factors if f.factor_type == "weather"]
        assert len(weather_factors) > 0

    @pytest.mark.asyncio
    async def test_result_includes_route_metadata(self):
        db = _mock_db()
        model = RouteRiskModel(db)
        origin = Point(lat=1.29, lon=103.85)   # Singapore
        dest   = Point(lat=25.20, lon=55.27)   # Dubai
        wps    = interpolate_waypoints(origin, dest, n=5)
        result = await model.score(origin, dest, wps)
        assert result.route_length_km > 5_000   # SGP→DXB ≈ 5800 km
        assert result.waypoints_scored == 5
        assert result.scored_at != ""
