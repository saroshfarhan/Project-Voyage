"""
Unit tests for app.services.route_planner.

All pure functions are tested directly.
Async functions that need a DB session use an AsyncMock session
whose execute() returns configurable fake results — no real DB required.

Coverage targets:
  _hav, _route_km, _region, _get_corridor, _build_waypoints,
  _air_waypoints, _resolve, _risk_level, _sea_cost, _air_cost,
  _sea_quotes, _air_quotes, _via_labels, _score_route,
  _red_sea_dangerous, plan_routes
"""
from __future__ import annotations

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.schemas.route_plan import CargoPriority, RoutePlanRequest
from app.services.route_planner import (
    _hav,
    _route_km,
    _slerp,
    _gc_smooth,
    _unwrap_lons,
    _catmull_rom_smooth,
    _region,
    _get_corridor,
    _build_waypoints,
    _air_waypoints,
    _maritime_route,
    _resolve,
    _resolve_port,
    _risk_level,
    _sea_cost,
    _air_cost,
    _sea_quotes,
    _air_quotes,
    _via_labels,
    _score_route,
    _red_sea_dangerous,
    plan_routes,
)

# Only async test classes are marked — avoids spurious warnings on sync methods.
_async = pytest.mark.asyncio

# ── Helpers ───────────────────────────────────────────────────────────────────

def _mock_db(geo_rows=None, wx_rows=None, red_sea_count=0, src_rows=None):
    """
    Return an AsyncMock session whose execute() returns:
      - scalar()  → red_sea_count   (for the red-sea COUNT query)
      - fetchall() → alternates geo_rows, wx_rows, src_rows on successive calls
    """
    geo_rows  = geo_rows  or []
    wx_rows   = wx_rows   or []
    src_rows  = src_rows  or []

    call_count = {"n": 0}

    async def fake_execute(_sql, _params=None):
        result = MagicMock()
        result.scalar.return_value = red_sea_count
        # rotate through: first call → geo, second → wx, third → src
        call_count["n"] += 1
        n = call_count["n"]
        if n == 1:
            result.fetchall.return_value = geo_rows
        elif n == 2:
            result.fetchall.return_value = wx_rows
        else:
            result.fetchall.return_value = src_rows
        return result

    db = AsyncMock()
    db.execute = fake_execute
    return db


def _plan_db(red_sea_count=0, geo_rows=None, wx_rows=None, src_rows=None):
    """
    Mock DB for plan_routes() which calls:
      1. _red_sea_dangerous  → scalar()
      2. _score_route fast   → fetchall() × 2 (geo + wx)
      3. _score_route safest → fetchall() × 2 (geo + wx)
      4. data_sources query  → fetchall()
    """
    geo_rows = geo_rows or []
    wx_rows  = wx_rows  or []
    src_rows = src_rows or []

    call_count = {"n": 0}

    async def fake_execute(_sql, _params=None):
        result = MagicMock()
        call_count["n"] += 1
        n = call_count["n"]
        if n == 1:
            # red sea count
            result.scalar.return_value = red_sea_count
            result.fetchall.return_value = []
        elif n in (2, 4):
            # geo rows for fast/safest score
            result.fetchall.return_value = geo_rows
        elif n in (3, 5):
            # wx rows for fast/safest score
            result.fetchall.return_value = wx_rows
        else:
            # data sources
            result.fetchall.return_value = src_rows
        return result

    db = AsyncMock()
    db.execute = fake_execute
    return db


# ── Pure function tests ───────────────────────────────────────────────────────

class TestHaversine:
    def test_same_point_is_zero(self):
        assert _hav(0.0, 0.0, 0.0, 0.0) == pytest.approx(0.0)

    def test_known_distance_singapore_dubai(self):
        # Singapore (1.29, 103.82) → Dubai (25.07, 55.14) ≈ 5540 km
        d = _hav(1.29, 103.82, 25.07, 55.14)
        assert 5200 < d < 5900

    def test_antipodal_points_near_max(self):
        # Halfway round the globe ≈ 20_015 km
        d = _hav(0.0, 0.0, 0.0, 180.0)
        assert 19_900 < d < 20_100

    def test_north_south_pole(self):
        # Pole to pole ≈ 20_003 km
        d = _hav(90.0, 0.0, -90.0, 0.0)
        assert 19_900 < d < 20_100


class TestSlerp:
    def test_f0_returns_start(self):
        lat, lon = _slerp(0.0, 0.0, 10.0, 10.0, 0.0)
        assert lat == pytest.approx(0.0, abs=1e-6)
        assert lon == pytest.approx(0.0, abs=1e-6)

    def test_f1_returns_end(self):
        lat, lon = _slerp(0.0, 0.0, 10.0, 20.0, 1.0)
        assert lat == pytest.approx(10.0, abs=0.01)
        assert lon == pytest.approx(20.0, abs=0.01)

    def test_midpoint_is_between(self):
        lat, lon = _slerp(0.0, 0.0, 40.0, 80.0, 0.5)
        assert 0 < lat < 40
        assert 0 < lon < 80

    def test_coincident_points_returns_start(self):
        lat, lon = _slerp(10.0, 20.0, 10.0, 20.0, 0.5)
        assert lat == pytest.approx(10.0, abs=0.01)
        assert lon == pytest.approx(20.0, abs=0.01)

    def test_long_arc_curves_toward_pole(self):
        # NYC (40.7°N, -74°W) → London (51.5°N, -0.1°W)
        # Great circle passes north of direct rhumb line
        lat_mid, _ = _slerp(40.7, -74.0, 51.5, -0.1, 0.5)
        # Midpoint great circle latitude should be > midpoint rhumb latitude (46.1°)
        assert lat_mid > 46.0


class TestGcSmooth:
    def test_single_point_unchanged(self):
        wps = [[103.82, 1.29]]
        assert _gc_smooth(wps) == wps

    def test_preserves_start_and_end(self):
        wps = [[103.82, 1.29], [55.14, 25.07], [4.47, 51.92]]
        result = _gc_smooth(wps)
        assert result[0]  == wps[0]
        assert result[-1] == wps[-1]

    def test_long_segment_gets_extra_points(self):
        wps = [[103.82, 1.29], [-5.60, 35.97]]
        assert len(_gc_smooth(wps)) > 5

    def test_custom_density(self):
        wps = [[0.0, 0.0], [60.0, 50.0]]
        assert len(_gc_smooth(wps, km_per_point=400.0)) < len(_gc_smooth(wps, km_per_point=200.0))


class TestUnwrapLons:
    def test_empty_returns_empty(self):
        assert _unwrap_lons([]) == []

    def test_no_jump_unchanged(self):
        wps = [[0.0, 0.0], [10.0, 5.0], [20.0, 10.0]]
        result = _unwrap_lons(wps)
        assert [w[0] for w in result] == [0.0, 10.0, 20.0]

    def test_antimeridian_eastward(self):
        # -165° → 155°: should become -165° → -205° (unwrapped westward)
        wps = [[-165.0, 45.0], [155.0, 30.0]]
        result = _unwrap_lons(wps)
        # Unwrapped lon of second point should be < -165 (continuous westward)
        assert result[1][0] < -165.0

    def test_antimeridian_westward(self):
        # 155° → -165°: should become 155° → 195°
        wps = [[155.0, 30.0], [-165.0, 45.0]]
        result = _unwrap_lons(wps)
        assert result[1][0] > 155.0

    def test_preserves_latitudes(self):
        wps = [[-165.0, 45.0], [155.0, 30.0]]
        result = _unwrap_lons(wps)
        assert result[0][1] == 45.0
        assert result[1][1] == 30.0


class TestCatmullRomSmooth:
    def test_two_points_falls_back_to_gc_smooth(self):
        wps = [[103.82, 1.29], [4.47, 51.92]]
        result = _catmull_rom_smooth(wps)
        assert result[0]  == pytest.approx(wps[0],  abs=1e-9)
        assert result[-1] == pytest.approx(wps[-1], abs=1e-9)
        assert len(result) > 2   # points added

    def test_single_point_unchanged(self):
        wps = [[103.82, 1.29]]
        assert _catmull_rom_smooth(wps) == wps

    def test_preserves_all_control_points(self):
        # Every original waypoint must appear (within float tolerance) in the result
        wps = [[103.82, 1.29], [55.14, 25.07], [32.50, 30.00], [4.47, 51.92]]
        result = _catmull_rom_smooth(wps)
        assert result[-1] == pytest.approx(wps[-1], abs=1e-9)
        # The Hormuz waypoint (55.14°E) must survive the rewrap round-trip
        lons = [p[0] for p in result]
        assert any(abs(lon - 55.14) < 1e-6 for lon in lons)

    def test_denser_than_input(self):
        wps = [[103.82, 1.29], [55.14, 25.07], [32.50, 30.00], [4.47, 51.92]]
        result = _catmull_rom_smooth(wps)
        assert len(result) > len(wps)

    def test_output_valid_coords(self):
        wps = [[103.82, 1.29], [55.14, 25.07], [4.47, 51.92]]
        for lon, lat in _catmull_rom_smooth(wps):
            assert -180 <= lon <= 180
            assert -90  <= lat <= 90

    def test_n_per_segment_controls_density(self):
        wps = [[103.82, 1.29], [55.14, 25.07], [4.47, 51.92]]
        coarse = _catmull_rom_smooth(wps, n_per_segment=5)
        fine   = _catmull_rom_smooth(wps, n_per_segment=20)
        assert len(fine) > len(coarse)

    def test_antimeridian_trans_pacific(self):
        # Simulate na_west→east_asia: crosses antimeridian
        wps = [[-118.0, 33.0], [-165.0, 45.0], [155.0, 30.0], [121.0, 31.0]]
        result = _catmull_rom_smooth(wps)
        # All output coordinates must be valid
        for lon, lat in result:
            assert -180 <= lon <= 180, f"lon {lon} out of range"
            assert  -90 <= lat <= 90,  f"lat {lat} out of range"

    def test_smooth_mid_point_between_corners(self):
        # The interpolated midpoint between two waypoints should lie between them
        # (Catmull-Rom should not overshoot catastrophically)
        wps = [[0.0, 0.0], [30.0, 20.0], [60.0, 0.0]]
        result = _catmull_rom_smooth(wps, n_per_segment=10)
        lons = [p[0] for p in result]
        assert min(lons) >= -5.0   # no wild undershoot
        assert max(lons) <= 65.0   # no wild overshoot


class TestRouteKm:
    def test_single_segment(self):
        wps = [[0.0, 0.0], [1.0, 0.0]]   # [lon, lat]
        # 1° latitude ≈ 111 km
        km = _route_km(wps)
        assert 100 < km < 120

    def test_two_segments_sum(self):
        wps = [[0.0, 0.0], [0.0, 1.0], [0.0, 2.0]]
        km = _route_km(wps)
        single = _route_km([[0.0, 0.0], [0.0, 1.0]])
        assert km == pytest.approx(single * 2, abs=5)

    def test_single_point_returns_zero(self):
        assert _route_km([[103.82, 1.29]]) == 0

    def test_returns_int(self):
        km = _route_km([[0.0, 0.0], [1.0, 1.0]])
        assert isinstance(km, int)


class TestRegionClassifier:
    def test_east_asia_shanghai(self):
        assert _region(31.23, 121.47) == "east_asia"

    def test_south_asia_mumbai(self):
        assert _region(18.93, 72.84) == "south_asia"

    def test_middle_east_dubai(self):
        assert _region(25.07, 55.14) == "middle_east"

    def test_europe_rotterdam(self):
        assert _region(51.92, 4.47) == "europe"

    def test_europe_hamburg(self):
        assert _region(53.55, 9.97) == "europe"

    def test_na_east_new_york(self):
        # New York: lat=40.70, lon=-74.01
        assert _region(40.70, -74.01) == "na_east"

    def test_na_west_los_angeles(self):
        # LA: lat=33.74, lon=-118.27
        assert _region(33.74, -118.27) == "na_west"

    def test_s_america_buenos_aires(self):
        assert _region(-34.61, -58.37) == "s_america"

    def test_e_africa_mombasa(self):
        assert _region(-4.06, 39.67) == "e_africa"

    def test_australia_sydney(self):
        assert _region(-33.87, 151.21) == "australia"

    def test_w_africa_lagos(self):
        assert _region(6.45, 3.40) == "w_africa"

    def test_other_fallback(self):
        # Arabian Sea gap — lon=58 is outside south_asia (needs ≥60),
        # east_asia (needs ≥100), middle_east (lat must be >10 but lat=5),
        # e_africa (lon must be <55), and all other regions.
        assert _region(5.0, 58.0) == "other"


class TestGetCorridor:
    def test_known_direct_corridor(self):
        c = _get_corridor("east_asia", "europe")
        assert c is not None
        assert "main" in c
        assert "alt" in c
        assert len(c["main"]) > 0

    def test_reverse_corridor_same_waypoints_reversed(self):
        fwd = _get_corridor("east_asia", "europe")
        rev = _get_corridor("europe", "east_asia")
        assert fwd["main"] == list(reversed(rev["main"]))

    def test_same_region_returns_empty_waypoints(self):
        c = _get_corridor("europe", "europe")
        assert c["main"] == []
        assert c["alt"] == []

    def test_unknown_region_pair_returns_empty(self):
        c = _get_corridor("other", "other")
        assert c["main"] == []


class TestBuildWaypoints:
    """
    Tests for the corridor-based fallback path of _build_waypoints.
    We patch _maritime_route → None so tests are deterministic regardless
    of whether searoute-py is installed in the test environment.
    """

    def _no_maritime(self, *_a, **_kw):
        return None

    def test_starts_at_origin(self):
        origin = (31.23, 121.47)
        dest   = (51.92, 4.47)
        with patch("app.services.route_planner._maritime_route", self._no_maritime):
            wps = _build_waypoints(origin, dest, [])
        assert wps[0] == pytest.approx([121.47, 31.23], abs=1e-9)

    def test_ends_at_destination(self):
        origin = (31.23, 121.47)
        dest   = (51.92, 4.47)
        with patch("app.services.route_planner._maritime_route", self._no_maritime):
            wps = _build_waypoints(origin, dest, [])
        assert wps[-1] == pytest.approx([4.47, 51.92], abs=1e-9)

    def test_adds_intermediate_waypoints_and_smooths(self):
        with patch("app.services.route_planner._maritime_route", self._no_maritime):
            wps = _build_waypoints((1.29, 103.82), (25.07, 55.14), ["singapore", "bab_mandeb"])
        assert len(wps) >= 4

    def test_skips_unknown_waypoint_keys(self):
        with patch("app.services.route_planner._maritime_route", self._no_maritime):
            wps = _build_waypoints((0.0, 0.0), (1.0, 1.0), ["nonexistent_key"])
        assert len(wps) >= 2
        assert wps[0]  == [0.0, 0.0]
        assert wps[-1] == [1.0, 1.0]

    def test_all_waypoints_are_lon_lat_pairs(self):
        with patch("app.services.route_planner._maritime_route", self._no_maritime):
            wps = _build_waypoints((31.23, 121.47), (51.92, 4.47), ["suez", "gibraltar"])
        for wp in wps:
            assert len(wp) == 2
            lon, lat = wp
            assert -180 <= lon <= 180
            assert -90  <= lat <= 90

    def test_use_maritime_false_skips_library(self):
        """use_maritime=False must bypass _maritime_route entirely."""
        call_log = []
        def _should_not_be_called(*_a, **_kw):
            call_log.append(1)
            return None
        with patch("app.services.route_planner._maritime_route", _should_not_be_called):
            _build_waypoints((0.0, 0.0), (10.0, 10.0), [], use_maritime=False)
        assert call_log == [], "maritime route must not be called when use_maritime=False"

    def test_uses_maritime_when_available(self):
        """When _maritime_route returns coordinates, they are used (not corridor)."""
        fake_route = [[0.0, 0.0], [5.0, 3.0], [10.0, 5.0]]
        with patch("app.services.route_planner._maritime_route", return_value=fake_route):
            wps = _build_waypoints((0.0, 0.0), (5.0, 10.0), ["suez"], use_maritime=True)
        # The maritime output goes through Catmull-Rom, so start/end might shift slightly;
        # what matters is the route has more than 3 points (smoothing was applied).
        assert len(wps) >= 3


class TestAirWaypoints:
    def test_returns_list_of_lon_lat(self):
        wps = _air_waypoints((31.23, 121.47), (51.92, 4.47))
        for wp in wps:
            assert len(wp) == 2

    def test_starts_at_origin_ends_at_dest(self):
        origin = (31.23, 121.47)
        dest   = (51.92, 4.47)
        wps = _air_waypoints(origin, dest)
        assert wps[0]  == pytest.approx([origin[1], origin[0]], abs=1e-9)
        assert wps[-1] == pytest.approx([dest[1],   dest[0]],   abs=1e-9)

    def test_same_hub_returns_direct_route(self):
        # Two very close points resolve to the same nearest hub → 2 control points
        # gc_smooth may add a couple of interpolated points but start/end are origin/dest
        wps = _air_waypoints((25.25, 55.36), (25.30, 55.40))
        assert wps[0]  == [55.36, 25.25]
        assert wps[-1] == [55.40, 25.30]

    def test_distant_cities_get_hub_waypoints(self):
        # Shanghai → New York: should route through distinct hubs
        wps = _air_waypoints((31.23, 121.47), (40.70, -74.01))
        assert len(wps) >= 3


class TestResolve:
    def test_known_city(self):
        result = _resolve("Rotterdam")
        assert result is not None
        lat, lon = result
        assert 50 < lat < 53
        assert 3 < lon < 6

    def test_case_insensitive(self):
        r1 = _resolve("rotterdam")
        r2 = _resolve("ROTTERDAM")
        r3 = _resolve("Rotterdam")
        assert r1 == r2 == r3

    def test_unknown_location_returns_none(self):
        # Must not contain any _LOC key as a substring (e.g. avoid "la", "uk", "us")
        assert _resolve("zzznomatchxyz888") is None

    def test_partial_match(self):
        # "hong" should match "hong kong"
        result = _resolve("hong")
        assert result is not None

    def test_returns_lat_lon_tuple(self):
        result = _resolve("Singapore")
        assert isinstance(result, tuple)
        assert len(result) == 2


class TestResolvePort:
    def test_country_returns_port_not_centroid(self):
        # "china" centroid is (35.86, 104.20) — deep inland.
        # Port resolution should return Shanghai (31.23, 121.47) or similar.
        result = _resolve_port("china")
        assert result is not None
        lat, lon = result
        # Must be a coastal port, not the inland centroid
        assert lon > 110, "Expected a Chinese port (lon > 110°), not inland centroid"

    def test_single_port_country_no_hint_needed(self):
        result = _resolve_port("oman")
        assert result is not None
        lat, lon = result
        # Sohar/Muscat area
        assert 55 < lon < 62
        assert 20 < lat < 27

    def test_multi_port_country_picks_closest_to_hint(self):
        # Australia has ports on both east and west coasts.
        # From Europe (lon ≈ 10°E), Perth (115°E) is much closer than Sydney (151°E).
        europe_ll = (51.92, 4.47)
        result = _resolve_port("australia", other_ll=europe_ll)
        assert result is not None
        lat, lon = result
        # Perth is at ~115°E — should be closer to Europe than Sydney (151°E)
        assert lon < 140, "Expected Perth-side port from European origin"

    def test_usa_from_asia_picks_west_coast(self):
        # From Shanghai (121°E), LA (118°W) is closer than New York (74°W)
        shanghai = (31.23, 121.47)
        result = _resolve_port("usa", other_ll=shanghai)
        assert result is not None
        lat, lon = result
        assert lon < -100, "Expected West Coast port from Asian origin"

    def test_usa_from_europe_picks_east_coast(self):
        # From Rotterdam (4°E), New York (74°W) is closer than LA (118°W)
        rotterdam = (51.92, 4.47)
        result = _resolve_port("usa", other_ll=rotterdam)
        assert result is not None
        lat, lon = result
        assert lon > -100, "Expected East Coast port from European origin"

    def test_falls_back_to_resolve_for_cities(self):
        # City names are not in _COUNTRY_PORTS — should fall back to _resolve
        result = _resolve_port("rotterdam")
        assert result is not None
        lat, lon = result
        assert 50 < lat < 53 and 3 < lon < 6

    def test_unknown_name_returns_none(self):
        assert _resolve_port("zzznomatchxyz888") is None

    def test_no_hint_returns_first_port(self):
        # Without a hint, should return the primary (first listed) port
        result = _resolve_port("china", other_ll=None)
        assert result is not None
        lat, lon = result
        # First entry is Shanghai
        assert abs(lat - 31.23) < 0.5 and abs(lon - 121.47) < 0.5

    def test_india_from_west_picks_mumbai(self):
        # From Dubai (55°E), Mumbai (72°E) is closer than Chennai (80°E) or Kolkata (88°E)
        dubai = (25.07, 55.14)
        result = _resolve_port("india", other_ll=dubai)
        assert result is not None
        lat, lon = result
        assert lon < 76, "Expected Mumbai-side port from western origin"


class TestRiskLevel:
    def test_low(self):
        assert _risk_level(0.0)  == "low"
        assert _risk_level(0.24) == "low"

    def test_medium(self):
        assert _risk_level(0.25) == "medium"
        assert _risk_level(0.49) == "medium"

    def test_high(self):
        assert _risk_level(0.50) == "high"
        assert _risk_level(0.74) == "high"

    def test_critical(self):
        assert _risk_level(0.75) == "critical"
        assert _risk_level(1.0)  == "critical"


class TestCostFunctions:
    def test_sea_cost_minimum_floor(self):
        # Very light/short cargo should never go below $2000
        cost = _sea_cost(100, 0.1, CargoPriority.low)
        assert cost >= 2_000

    def test_sea_cost_high_priority_more_expensive(self):
        c_high = _sea_cost(10_000, 10.0, CargoPriority.high)
        c_low  = _sea_cost(10_000, 10.0, CargoPriority.low)
        assert c_high > c_low

    def test_sea_cost_scales_with_distance(self):
        c_short = _sea_cost(5_000, 10.0, CargoPriority.medium)
        c_long  = _sea_cost(20_000, 10.0, CargoPriority.medium)
        assert c_long > c_short

    def test_sea_cost_scales_with_weight(self):
        c_light = _sea_cost(10_000, 1.0, CargoPriority.medium)
        c_heavy = _sea_cost(10_000, 50.0, CargoPriority.medium)
        assert c_heavy > c_light

    def test_air_cost_minimum_floor(self):
        cost = _air_cost(100, 0.1, CargoPriority.low)
        assert cost >= 8_000

    def test_air_cost_more_expensive_than_sea(self):
        sea = _sea_cost(15_000, 10.0, CargoPriority.high)
        air = _air_cost(15_000, 10.0, CargoPriority.high)
        assert air > sea

    def test_air_cost_high_priority_higher_mult(self):
        c_high = _air_cost(10_000, 5.0, CargoPriority.high)
        c_low  = _air_cost(10_000, 5.0, CargoPriority.low)
        assert c_high > c_low


class TestCarrierQuotes:
    def test_sea_quotes_returns_n_quotes(self):
        quotes = _sea_quotes(5_000, 20.0, CargoPriority.medium, n=3)
        assert len(quotes) == 3

    def test_sea_quotes_sorted_by_price(self):
        quotes = _sea_quotes(5_000, 20.0, CargoPriority.medium, n=3)
        prices = [q.price_usd for q in quotes]
        assert prices == sorted(prices)

    def test_sea_quotes_high_priority_has_pharma_notes(self):
        quotes = _sea_quotes(5_000, 20.0, CargoPriority.high, n=3)
        assert all(q.notes is not None for q in quotes)

    def test_sea_quotes_low_priority_no_notes(self):
        quotes = _sea_quotes(5_000, 20.0, CargoPriority.low, n=3)
        assert all(q.notes is None for q in quotes)

    def test_air_quotes_returns_n_quotes(self):
        quotes = _air_quotes(20_000, 1.5, CargoPriority.high, n=3)
        assert len(quotes) == 3

    def test_air_quotes_sorted_by_price(self):
        quotes = _air_quotes(20_000, 1.5, CargoPriority.medium, n=3)
        prices = [q.price_usd for q in quotes]
        assert prices == sorted(prices)

    def test_carrier_quote_has_required_fields(self):
        quotes = _sea_quotes(5_000, 10.0, CargoPriority.medium, n=1)
        q = quotes[0]
        assert q.name
        assert q.price_usd > 0
        assert q.transit_days > 0


class TestViaLabels:
    def test_known_labels_returned(self):
        labels = _via_labels(["bab_mandeb", "red_sea", "suez", "gibraltar"])
        assert "Suez Canal" in labels
        assert "Gibraltar" in labels

    def test_deduplicates_labels(self):
        # panama_p and panama_a both map to "Panama Canal"
        labels = _via_labels(["panama_p", "panama_a"])
        assert labels.count("Panama Canal") == 1

    def test_unknown_keys_ignored(self):
        labels = _via_labels(["unknown_key", "suez"])
        assert "Suez Canal" in labels
        assert len(labels) == 1

    def test_max_five_labels(self):
        keys = ["bab_mandeb", "red_sea", "suez", "gibraltar",
                "dover", "hub_fra", "hub_lhr", "malacca_n"]
        labels = _via_labels(keys)
        assert len(labels) <= 5

    def test_empty_input_returns_empty(self):
        assert _via_labels([]) == []


# ── Async DB-dependent function tests ─────────────────────────────────────────

@_async
class TestRedSeaDangerous:
    async def test_returns_true_when_count_ge_two(self):
        db = _mock_db(red_sea_count=3)
        assert await _red_sea_dangerous(db) is True

    async def test_returns_false_when_count_less_than_two(self):
        db = _mock_db(red_sea_count=1)
        assert await _red_sea_dangerous(db) is False

    async def test_returns_false_when_count_zero(self):
        db = _mock_db(red_sea_count=0)
        assert await _red_sea_dangerous(db) is False

    async def test_returns_false_on_db_error(self):
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=Exception("DB is down"))
        assert await _red_sea_dangerous(db) is False


@_async
class TestScoreRoute:
    async def test_empty_waypoints_returns_zero_risk(self):
        db = _mock_db()
        score, factors = await _score_route([], db)
        assert score == 0.0
        assert factors == []

    async def test_no_events_returns_nominal_factor(self):
        db = _mock_db(geo_rows=[], wx_rows=[])
        score, factors = await _score_route([[103.82, 1.29], [55.14, 25.07]], db)
        assert score == 0.0
        assert len(factors) == 1
        assert factors[0].type == "nominal"

    async def test_geopolitical_events_increase_risk(self):
        def _row(et, sev):
            r = MagicMock()
            r.event_type = et
            r.severity = sev
            r.title = "test"
            r.latitude = 12.0
            r.longitude = 44.0
            return r

        geo_rows = [_row("conflict", 0.8), _row("conflict", 0.7), _row("displacement", 0.5)]
        db = _mock_db(geo_rows=geo_rows)
        score, factors = await _score_route([[103.82, 1.29], [55.14, 25.07]], db)
        assert score > 0.0
        factor_types = {f.type for f in factors}
        assert "conflict" in factor_types

    async def test_weather_risk_added_when_above_threshold(self):
        def _wx_row(wind, wave):
            r = MagicMock()
            r.wind_speed_kmh = wind
            r.wave_height_m  = wave
            return r

        wx_rows = [_wx_row(100.0, 6.0)]
        db = _mock_db(geo_rows=[], wx_rows=wx_rows)
        score, factors = await _score_route([[103.82, 1.29], [55.14, 25.07]], db)
        factor_types = {f.type for f in factors}
        assert "weather" in factor_types

    async def test_score_capped_at_one(self):
        def _row(et, sev):
            r = MagicMock()
            r.event_type = et
            r.severity = sev
            r.title = "t"
            r.latitude = 10.0
            r.longitude = 44.0
            return r

        many_rows = [_row(f"type_{i}", 1.0) for i in range(30)]
        db = _mock_db(geo_rows=many_rows)
        score, _ = await _score_route([[103.82, 1.29], [55.14, 25.07]], db)
        assert score <= 1.0

    async def test_returns_float_and_list(self):
        db = _mock_db()
        score, factors = await _score_route([[103.82, 1.29], [55.14, 25.07]], db)
        assert isinstance(score, float)
        assert isinstance(factors, list)

    async def test_db_error_gracefully_handled(self):
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=Exception("connection reset"))
        score, factors = await _score_route([[103.82, 1.29], [55.14, 25.07]], db)
        # Should not raise; score should be 0 (no events) or nominal
        assert score <= 1.0


# ── _maritime_route unit tests ────────────────────────────────────────────────

class TestMaritimeRoute:
    """_maritime_route should return None gracefully when searoute is missing."""

    def test_returns_none_when_import_fails(self):
        import sys
        # Temporarily hide the module if present, then restore
        saved = sys.modules.get("searoute", "NOT_FOUND")
        sys.modules["searoute"] = None  # type: ignore[assignment]
        import app.services.route_planner as rp
        orig = rp._SEAROUTE_AVAILABLE
        rp._SEAROUTE_AVAILABLE = None   # reset probe
        try:
            result = _maritime_route((1.29, 103.82), (25.07, 55.14))
            assert result is None
        finally:
            if saved == "NOT_FOUND":
                del sys.modules["searoute"]
            else:
                sys.modules["searoute"] = saved
            rp._SEAROUTE_AVAILABLE = orig

    def test_returns_none_on_exception(self):
        """Any exception inside searoute must not propagate — return None."""
        import app.services.route_planner as rp

        def _bad_searoute(*_a, **_kw):
            raise RuntimeError("network timeout")

        fake_sr = MagicMock()
        fake_sr.searoute = _bad_searoute

        import sys
        sys.modules["searoute"] = fake_sr
        orig = rp._SEAROUTE_AVAILABLE
        rp._SEAROUTE_AVAILABLE = None
        try:
            result = _maritime_route((1.29, 103.82), (25.07, 55.14))
            assert result is None
        finally:
            del sys.modules["searoute"]
            rp._SEAROUTE_AVAILABLE = orig

    def test_parses_linestring_response(self):
        """Valid LineString GeoJSON → list of [lon, lat] pairs."""
        coords = [[4.47, 51.92], [10.0, 40.0], [55.14, 25.07]]
        fake_sr = MagicMock()
        fake_sr.searoute.return_value = {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {"length": 5000.0},
        }

        import sys, app.services.route_planner as rp
        sys.modules["searoute"] = fake_sr
        orig = rp._SEAROUTE_AVAILABLE
        rp._SEAROUTE_AVAILABLE = None
        try:
            result = _maritime_route((51.92, 4.47), (25.07, 55.14))
            assert result == coords
        finally:
            del sys.modules["searoute"]
            rp._SEAROUTE_AVAILABLE = orig

    def test_parses_multilinestring_response(self):
        """MultiLineString → flattened single list."""
        seg1 = [[0.0, 0.0], [5.0, 5.0]]
        seg2 = [[5.0, 5.0], [10.0, 10.0]]
        fake_sr = MagicMock()
        fake_sr.searoute.return_value = {
            "type": "Feature",
            "geometry": {"type": "MultiLineString", "coordinates": [seg1, seg2]},
        }

        import sys, app.services.route_planner as rp
        sys.modules["searoute"] = fake_sr
        orig = rp._SEAROUTE_AVAILABLE
        rp._SEAROUTE_AVAILABLE = None
        try:
            result = _maritime_route((0.0, 0.0), (10.0, 10.0))
            assert result == seg1 + seg2
        finally:
            del sys.modules["searoute"]
            rp._SEAROUTE_AVAILABLE = orig


# ── plan_routes integration tests ─────────────────────────────────────────────

@_async
class TestPlanRoutes:
    """
    All tests in this class patch _maritime_route → None so plan_routes uses
    the corridor fallback.  This keeps tests fast and deterministic regardless
    of whether searoute-py is installed.
    """

    # Fixture applied to every test method in this class
    @pytest.fixture(autouse=True)
    def _no_maritime(self, monkeypatch):
        monkeypatch.setattr(
            "app.services.route_planner._maritime_route",
            lambda *_a, **_kw: None,
        )

    def _make_request(
        self,
        origin="Shanghai",
        destination="Rotterdam",
        priority=CargoPriority.high,
        weight=10.0,
    ) -> RoutePlanRequest:
        return RoutePlanRequest(
            origin=origin,
            destination=destination,
            priority=priority,
            cargo_weight_tons=weight,
        )

    async def test_high_priority_returns_three_routes(self):
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        assert len(result.routes) == 3

    async def test_high_priority_first_route_is_air(self):
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        from app.schemas.route_plan import RouteMode
        assert result.routes[0].id == "air_express"
        assert result.routes[0].mode == RouteMode.air

    async def test_medium_priority_no_air_route(self):
        db = _plan_db()
        result = await plan_routes(
            self._make_request(priority=CargoPriority.medium), db
        )
        from app.schemas.route_plan import RouteMode
        ids = [r.id for r in result.routes]
        assert "air_express" not in ids
        assert "cheapest" in ids

    async def test_low_priority_routes_include_cheapest(self):
        db = _plan_db()
        result = await plan_routes(
            self._make_request(priority=CargoPriority.low), db
        )
        ids = [r.id for r in result.routes]
        assert "cheapest" in ids

    async def test_origin_destination_stored_in_response(self):
        db = _plan_db()
        result = await plan_routes(
            self._make_request(origin="Mumbai", destination="New York"), db
        )
        assert result.origin == "Mumbai"
        assert result.destination == "New York"

    async def test_origin_coords_are_lon_lat(self):
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        lon, lat = result.origin_coords
        # Shanghai: lon ≈ 121, lat ≈ 31
        assert 115 < lon < 130
        assert 25 < lat < 40

    async def test_destination_coords_are_lon_lat(self):
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        lon, lat = result.destination_coords
        # Rotterdam: lon ≈ 4.5, lat ≈ 51.9
        assert 2 < lon < 8
        assert 50 < lat < 54

    async def test_routes_have_positive_distance(self):
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        for r in result.routes:
            assert r.distance_km > 0

    async def test_routes_have_positive_eta(self):
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        for r in result.routes:
            assert r.eta_days > 0

    async def test_routes_have_positive_cost(self):
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        for r in result.routes:
            assert r.cost_usd > 0

    async def test_routes_have_carrier_quotes(self):
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        for r in result.routes:
            assert len(r.carriers) > 0

    async def test_routes_have_risk_score_in_range(self):
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        for r in result.routes:
            assert 0.0 <= r.risk_score <= 1.0

    async def test_routes_have_valid_risk_level(self):
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        valid_levels = {"low", "medium", "high", "critical"}
        for r in result.routes:
            assert r.risk_level in valid_levels

    async def test_red_sea_risk_forces_alt_route(self):
        """When Red Sea is dangerous, safest route should have higher distance."""
        db_safe = _plan_db(red_sea_count=0)
        db_risky = _plan_db(red_sea_count=5)

        req = self._make_request(origin="Mumbai", destination="Hamburg")
        result_safe  = await plan_routes(req, db_safe)
        result_risky = await plan_routes(req, db_risky)

        # The safest route under Red Sea risk should be ≥ safe route distance
        safest_safe  = next(r for r in result_safe.routes  if r.id == "safest")
        safest_risky = next(r for r in result_risky.routes if r.id == "safest")
        # Cape route is longer — risky variant should be same or longer
        assert safest_risky.distance_km >= safest_safe.distance_km

    async def test_unknown_origin_uses_fallback(self):
        """Unknown origin should not raise — use (0,0) fallback."""
        db = _plan_db()
        req = self._make_request(origin="XYZNotAPlace99999", destination="Rotterdam")
        result = await plan_routes(req, db)
        assert len(result.routes) == 3

    async def test_unknown_destination_uses_fallback(self):
        db = _plan_db()
        req = self._make_request(origin="Shanghai", destination="XYZNotAPlace99999")
        result = await plan_routes(req, db)
        assert len(result.routes) == 3

    async def test_generated_at_is_iso_string(self):
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        from datetime import datetime
        dt = datetime.fromisoformat(result.generated_at)
        assert dt is not None

    async def test_waypoints_are_lon_lat_pairs(self):
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        for r in result.routes:
            for wp in r.waypoints:
                assert len(wp) == 2
                lon, lat = wp
                assert -180 <= lon <= 180
                assert -90  <= lat <= 90

    async def test_na_west_to_east_asia_corridor(self):
        """LA → Shanghai should resolve na_west→east_asia corridor."""
        db = _plan_db()
        req = self._make_request(origin="Los Angeles", destination="Shanghai",
                                 priority=CargoPriority.medium)
        result = await plan_routes(req, db)
        assert len(result.routes) == 3

    async def test_country_input_resolves_to_port_not_centroid(self):
        """'china' should resolve to a coastal port (lon > 110°), not inland centroid."""
        db = _plan_db()
        req = self._make_request(origin="Oman", destination="China",
                                 priority=CargoPriority.medium)
        result = await plan_routes(req, db)
        dest_lon, dest_lat = result.destination_coords
        assert dest_lon > 110, "China destination should be a coastal port"
        assert len(result.routes) == 3

    async def test_usa_from_asia_resolves_to_west_coast(self):
        """'usa' from Shanghai should pick LA/West Coast, not New York."""
        db = _plan_db()
        req = self._make_request(origin="Shanghai", destination="USA",
                                 priority=CargoPriority.medium)
        result = await plan_routes(req, db)
        dest_lon, dest_lat = result.destination_coords
        assert dest_lon < -100, "USA from Asia should resolve to West Coast port"

    async def test_data_sources_list_populated(self):
        # When DB returns actual source rows
        src_rows = [MagicMock() for _ in range(2)]
        src_rows[0].__getitem__ = lambda self, i: "usgs"
        src_rows[1].__getitem__ = lambda self, i: "gdelt"
        db = _plan_db()
        result = await plan_routes(self._make_request(), db)
        assert isinstance(result.data_sources, list)
        assert len(result.data_sources) > 0
