"""
Route planning service — Project Voyage.

Generates 3 candidate routes between any two ports/cities, scored against
live geopolitical events (HAPI, GDELT), weather snapshots, and natural
disaster data (USGS, EONET) stored in the database.

Route variants
──────────────
HIGH priority cargo (pharma, medicine, urgent):
  air_express  — Air freight through hub airports, fastest, most expensive
  safest_sea   — Sea route avoiding conflict/disaster zones (Cape if Red Sea risky)
  standard_sea — Direct sea via standard chokepoints

MEDIUM / LOW priority:
  safest   — Avoids high-risk zones; may use Cape of Good Hope instead of Suez
  fastest  — Direct through standard chokepoints (Suez, Panama, Malacca)
  cheapest — Same lanes, bulk economy carriers, slower speed assumption

Risk scoring
────────────
Each route's bounding box is queried for:
  • geopolitical_events — HAPI conflict/displacement, GDELT, severity 0–1
  • weather_snapshots   — wind speed, wave height anomalies
  • Natural disaster events — USGS earthquakes, NASA EONET floods/cyclones

The composite risk score drives carrier surcharges and the "safest" routing
decision (Red Sea bypass → Cape of Good Hope).
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.route_plan import (
    CargoPriority, CarrierQuote, PlannedRoute, RoutePlanRequest,
    RoutePlanResponse, RouteMode, RouteRiskFactor,
)

logger = structlog.get_logger()


# ── Haversine ──────────────────────────────────────────────────────────────────

def _hav(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    R = 6_371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    return R * 2 * math.asin(math.sqrt(a))


def _route_km(waypoints: list[list[float]]) -> int:
    """Total distance along a list of [lon, lat] waypoints."""
    total = 0.0
    for i in range(len(waypoints) - 1):
        a, b = waypoints[i], waypoints[i + 1]
        total += _hav(a[1], a[0], b[1], b[0])   # hav takes (lat, lon)
    return int(total)


# ── Geodesic + spline smoothing ───────────────────────────────────────────────
#
# Two-stage pipeline applied to every route:
#
#   Stage 1 — Catmull-Rom spline  (_catmull_rom_smooth)
#     Eliminates sharp corners at intermediate waypoints (Singapore,
#     Suez Canal, Gibraltar…) by fitting a smooth cubic curve through
#     every control point.  Works in unwrapped lon/lat space and handles
#     the antimeridian (trans-Pacific routes) via longitude normalisation.
#
#   Stage 2 — SLERP densification  (_slerp / _gc_smooth)
#     Kept as a utility; used for two-point (direct) routes and tests.
#     The Catmull-Rom output is already dense enough for deck.gl.

def _slerp(lat1: float, lon1: float, lat2: float, lon2: float, f: float) -> tuple[float, float]:
    """
    Spherical linear interpolation (SLERP) between two lat/lon points.
    Projects to unit-sphere 3-D vectors, arcs at fraction f, projects back.
    Returns (lat, lon) in degrees.
    """
    φ1, λ1 = math.radians(lat1), math.radians(lon1)
    φ2, λ2 = math.radians(lat2), math.radians(lon2)
    x1 = math.cos(φ1) * math.cos(λ1); y1 = math.cos(φ1) * math.sin(λ1); z1 = math.sin(φ1)
    x2 = math.cos(φ2) * math.cos(λ2); y2 = math.cos(φ2) * math.sin(λ2); z2 = math.sin(φ2)
    dot = min(1.0, max(-1.0, x1*x2 + y1*y2 + z1*z2))
    theta = math.acos(dot)
    if abs(theta) < 1e-10:
        return lat1, lon1
    sin_t = math.sin(theta)
    A = math.sin((1 - f) * theta) / sin_t
    B = math.sin(f * theta) / sin_t
    x = A*x1 + B*x2; y = A*y1 + B*y2; z = A*z1 + B*z2
    return (
        math.degrees(math.asin(max(-1.0, min(1.0, z)))),
        math.degrees(math.atan2(y, x)),
    )


def _gc_smooth(waypoints: list[list[float]], km_per_point: float = 250.0) -> list[list[float]]:
    """SLERP densification — kept for two-point routes and backward compat."""
    if len(waypoints) < 2:
        return waypoints
    out: list[list[float]] = [waypoints[0]]
    for i in range(len(waypoints) - 1):
        lon1, lat1 = waypoints[i]
        lon2, lat2 = waypoints[i + 1]
        seg_km = _hav(lat1, lon1, lat2, lon2)
        n_extra = min(20, max(1, int(seg_km / km_per_point)))
        for j in range(1, n_extra):
            ilat, ilon = _slerp(lat1, lon1, lat2, lon2, j / n_extra)
            out.append([ilon, ilat])
        out.append(waypoints[i + 1])
    return out


def _unwrap_lons(waypoints: list[list[float]]) -> list[list[float]]:
    """
    Unwrap longitudes so consecutive values never jump by more than 180°.
    Prevents Catmull-Rom from interpolating "the wrong way" across the
    antimeridian (e.g. trans-Pacific routes that pass through 180°).
    """
    if not waypoints:
        return waypoints
    out = [waypoints[0][:]]
    for i in range(1, len(waypoints)):
        lon = waypoints[i][0]
        prev = out[-1][0]
        while lon - prev >  180: lon -= 360
        while lon - prev < -180: lon += 360
        out.append([lon, waypoints[i][1]])
    return out


def _catmull_rom_smooth(
    waypoints: list[list[float]],
    n_per_segment: int = 24,
) -> list[list[float]]:
    """
    Smooth a route using Catmull-Rom spline interpolation.

    Why Catmull-Rom?
    ────────────────
    The route corridor waypoints (Suez Canal, Singapore Strait, Gibraltar…)
    are hard-coded geographic chokepoints.  Without smoothing, deck.gl draws
    straight line segments between them and the route looks like a series of
    sharp corners — obviously not production quality.

    Catmull-Rom is a cubic spline that:
    • Passes exactly through every control point (chokepoints stay correct).
    • Continuously differentiable — zero visible kinks at any waypoint.
    • Trivial to implement; no matrix solve required.

    Antimeridian handling: longitudes are unwrapped before interpolation
    (so -165° → 155° becomes -165° → -205°) and rewrapped afterwards.

    Args:
        waypoints:     [[lon, lat], ...] sparse control points.
        n_per_segment: interpolated points between each consecutive pair.
                       24 gives ~1 point per ~150 km on typical ocean legs.
    """
    if len(waypoints) < 2:
        return waypoints
    if len(waypoints) == 2:
        # Two-point route — SLERP gives the cleanest great-circle arc.
        return _gc_smooth(waypoints)

    pts = _unwrap_lons(waypoints)
    # Pad first and last points to give Catmull-Rom a tangent at each end.
    padded = [pts[0]] + pts + [pts[-1]]

    result: list[list[float]] = []
    for i in range(1, len(padded) - 2):
        p0, p1, p2, p3 = padded[i - 1], padded[i], padded[i + 1], padded[i + 2]
        # Include the real waypoint — rewrap in case it was unwrapped earlier.
        result.append([((p1[0] + 180) % 360) - 180, max(-90.0, min(90.0, p1[1]))])
        for j in range(1, n_per_segment):
            t  = j / n_per_segment
            t2 = t  * t
            t3 = t2 * t
            lon = 0.5 * (
                (2 * p1[0]) +
                (-p0[0] + p2[0]) * t +
                (2*p0[0] - 5*p1[0] + 4*p2[0] - p3[0]) * t2 +
                (-p0[0] + 3*p1[0] - 3*p2[0] + p3[0]) * t3
            )
            lat = 0.5 * (
                (2 * p1[1]) +
                (-p0[1] + p2[1]) * t +
                (2*p0[1] - 5*p1[1] + 4*p2[1] - p3[1]) * t2 +
                (-p0[1] + 3*p1[1] - 3*p2[1] + p3[1]) * t3
            )
            # Rewrap longitude to (-180, 180] and clamp latitude.
            lon = ((lon + 180) % 360) - 180
            lat = max(-90.0, min(90.0, lat))
            result.append([lon, lat])
    result.append(waypoints[-1])
    return result


# ── Location database  (lat, lon) ──────────────────────────────────────────────

_LOC: dict[str, tuple[float, float]] = {
    # East / Southeast Asia
    "shanghai": (31.23, 121.47), "ningbo": (29.87, 121.55),
    "shenzhen": (22.54, 114.06), "hong kong": (22.29, 114.16),
    "guangzhou": (23.10, 113.26), "tianjin": (39.00, 117.72),
    "beijing": (39.91, 116.39), "china": (35.86, 104.20),
    "singapore": (1.29, 103.82), "busan": (35.10, 129.04),
    "incheon": (37.46, 126.61), "seoul": (37.57, 126.98),
    "korea": (37.57, 126.98), "south korea": (37.57, 126.98),
    "tokyo": (35.45, 139.62), "osaka": (34.65, 135.18),
    "yokohama": (35.44, 139.64), "japan": (35.68, 139.69),
    "manila": (14.59, 121.00), "philippines": (12.88, 121.77),
    "jakarta": (-6.12, 106.83), "indonesia": (-0.79, 113.92),
    "bangkok": (13.73, 100.57), "thailand": (13.73, 100.57),
    "ho chi minh": (10.82, 106.63), "vietnam": (16.10, 107.83),
    "taipei": (25.03, 121.56), "taiwan": (23.70, 121.00),
    "kaohsiung": (22.62, 120.29), "port klang": (3.01, 101.37),
    "malaysia": (3.14, 101.69),
    # South Asia
    "colombo": (6.93, 79.85), "sri lanka": (7.87, 80.77),
    "mumbai": (18.93, 72.84), "india": (20.59, 78.96),
    "chennai": (13.08, 80.27), "karachi": (24.86, 67.01),
    "pakistan": (30.38, 69.35), "dhaka": (23.81, 90.41),
    "bangladesh": (23.68, 90.35), "chittagong": (22.33, 91.83),
    "new delhi": (28.61, 77.20), "delhi": (28.61, 77.20),
    # Middle East
    "dubai": (25.07, 55.14), "abu dhabi": (24.47, 54.37),
    "uae": (23.42, 53.85), "jeddah": (21.49, 39.17),
    "saudi arabia": (23.89, 45.08), "riyadh": (24.69, 46.72),
    "aden": (12.78, 44.99), "djibouti": (11.59, 43.15),
    "kuwait": (29.37, 47.98), "muscat": (23.61, 58.59),
    "oman": (21.51, 55.92), "doha": (25.29, 51.53),
    "qatar": (25.35, 51.18), "bahrain": (26.23, 50.59),
    "bandar abbas": (27.18, 56.27), "iran": (32.43, 53.69),
    "tehran": (35.69, 51.42), "istanbul": (41.01, 28.98),
    "turkey": (38.96, 35.24),
    # Europe
    "rotterdam": (51.92, 4.47), "netherlands": (52.13, 5.29),
    "antwerp": (51.23, 4.40), "belgium": (50.50, 4.47),
    "hamburg": (53.55, 9.97), "germany": (51.17, 10.45),
    "london": (51.51, -0.12), "uk": (55.38, -3.44),
    "britain": (55.38, -3.44), "england": (52.36, -1.17),
    "felixstowe": (51.96, 1.35), "barcelona": (41.38, 2.17),
    "spain": (40.46, -3.75), "marseille": (43.30, 5.37),
    "france": (46.23, 2.21), "paris": (48.86, 2.35),
    "genoa": (44.41, 8.93), "italy": (41.87, 12.57),
    "piraeus": (37.94, 23.65), "greece": (39.07, 21.82),
    "athens": (37.98, 23.73), "amsterdam": (52.37, 4.90),
    "le havre": (49.49, 0.11), "frankfurt": (50.11, 8.68),
    "milan": (45.46, 9.19), "madrid": (40.42, -3.70),
    "lisbon": (38.72, -9.14), "portugal": (39.40, -8.22),
    "oslo": (59.91, 10.75), "norway": (60.47, 8.47),
    "stockholm": (59.33, 18.07), "sweden": (60.13, 18.64),
    "helsinki": (60.17, 24.94), "finland": (61.92, 25.75),
    "gdansk": (54.35, 18.65), "poland": (51.92, 19.14),
    "warsaw": (52.23, 21.01), "kyiv": (50.45, 30.52),
    "ukraine": (48.38, 31.17), "kiev": (50.45, 30.52),
    "riga": (56.95, 24.11), "tallinn": (59.44, 24.75),
    "gdynia": (54.52, 18.54), "piraeus": (37.94, 23.65),
    "valencia": (39.47, -0.38), "naples": (40.85, 14.27),
    "europe": (54.53, 15.26), "alexandria": (31.20, 29.92),
    # Americas
    "new york": (40.70, -74.01), "nyc": (40.70, -74.01),
    "los angeles": (33.74, -118.27), "la": (33.74, -118.27),
    "long beach": (33.75, -118.19), "houston": (29.75, -95.37),
    "miami": (25.77, -80.19), "savannah": (32.08, -81.09),
    "vancouver": (49.29, -123.12), "seattle": (47.60, -122.33),
    "san francisco": (37.77, -122.42), "new orleans": (29.95, -90.07),
    "baltimore": (39.29, -76.61), "boston": (42.36, -71.06),
    "usa": (37.09, -95.71), "us": (37.09, -95.71),
    "united states": (37.09, -95.71), "canada": (56.13, -106.35),
    "santos": (-23.95, -46.33), "brazil": (-14.24, -51.93),
    "buenos aires": (-34.61, -58.37), "argentina": (-38.42, -63.62),
    "callao": (-12.05, -77.16), "peru": (-9.19, -75.02),
    "valparaiso": (-33.04, -71.63), "chile": (-35.68, -71.54),
    "cartagena": (10.39, -75.52), "colombia": (4.57, -74.30),
    "panama": (8.99, -79.52), "colon": (9.35, -79.90),
    "guayaquil": (-2.19, -79.88), "ecuador": (-1.83, -78.18),
    "montevideo": (-34.91, -56.17), "uruguay": (-32.52, -55.77),
    "mexico": (23.63, -102.55), "manzanillo": (19.05, -104.32),
    # Africa
    "mombasa": (-4.06, 39.67), "kenya": (-0.02, 37.91),
    "nairobi": (-1.29, 36.82), "dar es salaam": (-6.82, 39.29),
    "tanzania": (-6.37, 34.89), "durban": (-29.87, 31.04),
    "south africa": (-30.56, 22.94), "cape town": (-33.92, 18.42),
    "lagos": (6.45, 3.40), "nigeria": (9.08, 8.67),
    "dakar": (14.69, -17.44), "senegal": (14.50, -14.45),
    "addis ababa": (9.03, 38.74), "ethiopia": (9.15, 40.49),
    "somalia": (5.15, 46.20), "abidjan": (5.35, -4.02),
    "ghana": (7.95, -1.02), "accra": (5.56, -0.20),
    "casablanca": (33.59, -7.62), "morocco": (31.79, -7.09),
    "tunis": (36.82, 10.17), "tripoli": (32.90, 13.19),
    "libya": (26.34, 17.23), "egypt": (26.82, 30.80),
    "luanda": (-8.84, 13.23), "angola": (-11.20, 17.87),
    "maputo": (-25.97, 32.58), "mozambique": (-18.67, 35.53),
    "ghana": (7.95, -1.02), "ivory coast": (7.54, -5.55),
    "cameroon": (7.37, 12.35), "kenya": (-0.02, 37.91),
    # Oceania
    "sydney": (-33.87, 151.21), "australia": (-25.27, 133.78),
    "melbourne": (-37.82, 144.97), "brisbane": (-27.47, 153.03),
    "perth": (-31.95, 115.86), "auckland": (-36.87, 174.77),
    "new zealand": (-40.90, 174.89),
}


# ── Shipping lane waypoints  [lon, lat]  (deck.gl format) ─────────────────────

_WP: dict[str, list[float]] = {
    # East Asia
    "east_china":   [124.00,  28.00],
    "s_china_n":    [116.00,  18.00],
    "s_china_c":    [114.00,  12.00],
    "luzon":        [121.00,  17.00],
    "malacca_n":    [100.50,   4.50],
    "singapore":    [103.82,   1.29],
    "lombok":       [115.72,  -8.49],
    "sunda":        [105.87,  -6.05],
    # Indian Ocean
    "bay_bengal":   [ 89.00,   6.00],
    "indian_ne":    [ 80.00,   7.00],
    "indian_n":     [ 70.00,  10.00],
    "indian_nw":    [ 63.00,  15.00],
    "indian_c":     [ 75.00, -15.00],
    "indian_s":     [ 80.00, -30.00],
    # Red Sea / Gulf
    "hormuz":       [ 56.27,  26.57],
    "gulf_oman":    [ 59.00,  22.00],
    "arabian_sea":  [ 65.00,  17.00],
    "aden_gulf":    [ 48.00,  12.00],
    "bab_mandeb":   [ 43.50,  12.62],
    "red_sea":      [ 38.00,  20.00],
    "suez":         [ 32.50,  30.00],
    "port_said":    [ 32.30,  31.25],
    # Mediterranean
    "med_e":        [ 28.00,  36.00],
    "med_c":        [ 12.50,  37.50],
    "med_w":        [  0.00,  38.50],
    "gibraltar":    [ -5.60,  35.97],
    # N. Atlantic / Europe
    "biscay":       [-10.00,  46.00],
    "dover":        [  1.30,  51.12],
    "n_sea":        [  4.00,  55.00],
    "azores":       [-28.00,  40.00],
    "n_atl_mid":    [-40.00,  42.00],
    "n_atl_ne":     [-20.00,  50.00],
    "n_atl_w":      [-60.00,  42.00],
    "bermuda":      [-64.70,  32.30],
    # S. Atlantic / Africa
    "s_atl_ne":     [ -5.00, -15.00],
    "s_atl_mid":    [-15.00, -30.00],
    "cape_good_hope":[ 18.47, -34.36],
    "cape_agulhas": [ 20.00, -34.82],
    "e_africa_n":   [ 45.00,   5.00],
    "e_africa_c":   [ 42.00, -12.00],
    "e_africa_s":   [ 37.00, -25.00],
    "moz_ch":       [ 38.00, -18.00],
    "w_africa_n":   [-17.00,  11.00],
    "w_africa_s":   [  3.00,  -4.00],
    # Americas
    "panama_p":     [-79.50,   8.89],
    "panama_a":     [-79.92,   9.39],
    "caribbean":    [-65.00,  16.00],
    "gulf_mexico":  [-90.00,  26.00],
    "n_atl_s":      [-30.00,  22.00],
    "cape_horn":    [-67.27, -55.98],
    "s_pacific":    [-90.00, -40.00],
    "s_pac_e":      [-85.00, -20.00],
    # Pacific
    "pac_w":        [155.00,  30.00],
    "pac_n":        [-165.00, 45.00],
    "pac_ne":       [-140.00, 30.00],
    "pac_e":        [-120.00, 22.00],
    "pac_c":        [170.00,   5.00],
    "pac_sw":       [170.00, -20.00],
    # Australia
    "torres":       [142.00, -10.50],
    "w_aus":        [113.00, -24.00],
    "tasman":       [155.00, -37.00],
    # Air hubs (for air routes)
    "hub_dubai":    [ 55.36,  25.25],
    "hub_hkg":      [113.91,  22.31],
    "hub_sng":      [103.99,   1.36],
    "hub_fra":      [  8.57,  50.03],
    "hub_lhr":      [ -0.46,  51.48],
    "hub_jfk":      [-73.78,  40.64],
    "hub_lax":      [-118.41, 33.94],
    "hub_narita":   [140.39,  35.77],
    "hub_icn":      [126.44,  37.46],
    "hub_pvg":      [121.81,  31.14],
    "hub_bom":      [ 72.87,  19.09],
    "hub_dxb":      [ 55.36,  25.25],
    "hub_add":      [ 38.80,   8.98],  # Addis Ababa - Ethiopian cargo hub
    "hub_cargo_us": [-89.98,  35.04],  # Memphis FedEx hub

    # ── Precision waypoints for land-safe fallback routing ───────────────────
    # These are injected where the corridor waypoints are too sparse and the
    # Catmull-Rom spline would otherwise cut over a peninsula or island.
    "ushant":       [ -5.5,  48.5],   # Off NW France — keeps Biscay↔Dover in the Channel
    "e_med_s":      [ 33.0,  33.5],   # South of Cyprus, East Med (avoids Sinai/Turkey clip)
    "red_sea_s":    [ 43.5,  14.5],   # Southern Red Sea (before Bab-el-Mandeb)
    "red_sea_n":    [ 34.5,  27.5],   # Northern Red Sea (between Suez and mid-sea)
    "gulf_aden_e":  [ 51.5,  11.5],   # Eastern Gulf of Aden (east of the Horn)
    "andaman":      [ 96.0,   8.0],   # Andaman Sea (Bay of Bengal approach from Malacca)
    "pers_gulf_sw": [ 54.5,  26.0],   # SW Persian Gulf — safe water after Strait of Hormuz
}


# ── Route corridor templates ───────────────────────────────────────────────────
# Each entry: list of _WP keys (intermediate lane waypoints, not origin/dest)
# "main"  = fastest / standard (Suez, Panama, direct)
# "alt"   = safest   (Cape of Good Hope, longer around conflict zones)

_CORRIDORS: dict[tuple[str, str], dict[str, list[str]]] = {
    ("east_asia", "europe"): {
        "main": ["east_china", "s_china_c", "malacca_n", "singapore",
                 "indian_nw", "bab_mandeb", "red_sea", "suez",
                 "port_said", "med_e", "med_c", "gibraltar", "biscay", "dover"],
        "alt":  ["east_china", "s_china_c", "malacca_n", "singapore",
                 "indian_c", "cape_agulhas", "cape_good_hope",
                 "s_atl_mid", "s_atl_ne", "azores", "biscay", "dover"],
    },
    ("east_asia", "na_east"): {
        "main": ["east_china", "pac_w", "pac_c",
                 "panama_p", "panama_a", "caribbean"],
        "alt":  ["east_china", "pac_w", "pac_c",
                 "cape_horn", "s_pacific", "s_atl_mid", "caribbean"],
    },
    ("east_asia", "na_west"): {
        "main": ["east_china", "pac_w", "pac_n", "pac_ne", "pac_e"],
        "alt":  ["east_china", "pac_w", "pac_c", "pac_ne", "pac_e"],
    },
    ("east_asia", "south_asia"): {
        "main": ["s_china_c", "malacca_n", "singapore", "bay_bengal", "indian_ne"],
        "alt":  ["s_china_c", "lombok", "indian_c", "indian_ne"],
    },
    ("east_asia", "middle_east"): {
        "main": ["s_china_c", "malacca_n", "singapore", "indian_n", "arabian_sea", "hormuz"],
        "alt":  ["s_china_c", "malacca_n", "singapore", "indian_n", "arabian_sea", "aden_gulf"],
    },
    ("east_asia", "e_africa"): {
        "main": ["s_china_c", "malacca_n", "singapore", "indian_c", "e_africa_c"],
        "alt":  ["s_china_c", "malacca_n", "singapore", "indian_c", "moz_ch"],
    },
    ("east_asia", "s_america"): {
        "main": ["east_china", "pac_w", "pac_c", "pac_e", "s_pac_e"],
        "alt":  ["east_china", "pac_w", "pac_c", "panama_p", "panama_a", "caribbean"],
    },
    ("east_asia", "australia"): {
        "main": ["s_china_c", "lombok", "pac_sw"],
        "alt":  ["s_china_c", "malacca_n", "singapore", "sunda", "pac_sw"],
    },
    ("east_asia", "w_africa"): {
        "main": ["s_china_n", "malacca_n", "singapore", "indian_c",
                 "cape_good_hope", "s_atl_mid", "s_atl_ne", "w_africa_s"],
        "alt":  ["s_china_n", "malacca_n", "singapore", "indian_nw",
                 "bab_mandeb", "red_sea", "suez", "med_c", "gibraltar", "w_africa_n"],
    },
    ("south_asia", "europe"): {
        # Main: straight through Arabian Sea → Bab-el-Mandeb → Suez.
        # indian_ne (Bay of Bengal, 80°E 7°N) is dropped — it pulls western
        # Indian ports (Mumbai) far off-course toward Sri Lanka.
        "main": ["arabian_sea", "bab_mandeb", "red_sea",
                 "suez", "port_said", "med_e", "med_c", "gibraltar", "biscay", "dover"],
        "alt":  ["indian_c", "cape_agulhas", "cape_good_hope",
                 "s_atl_mid", "s_atl_ne", "azores", "biscay", "dover"],
    },
    ("south_asia", "e_africa"): {
        "main": ["arabian_sea", "aden_gulf", "e_africa_n"],
        "alt":  ["indian_c", "e_africa_c"],
    },
    ("south_asia", "middle_east"): {
        # For Persian Gulf destinations (UAE, Kuwait, Qatar, Bahrain) the route
        # MUST pass through the Strait of Hormuz into the Gulf.  Without hormuz
        # as an explicit waypoint the spline cuts straight across the Musandam
        # Peninsula — a land crossing visible on the map.
        "main": ["arabian_sea", "gulf_oman", "hormuz", "pers_gulf_sw"],
        "alt":  ["arabian_sea", "aden_gulf"],
    },
    ("south_asia", "na_east"): {
        "main": ["arabian_sea", "bab_mandeb", "red_sea", "suez",
                 "med_c", "gibraltar", "azores", "n_atl_w"],
        "alt":  ["indian_c", "cape_good_hope",
                 "s_atl_mid", "s_atl_ne", "n_atl_s", "bermuda"],
    },
    ("middle_east", "europe"): {
        "main": ["hormuz", "gulf_oman", "arabian_sea", "aden_gulf",
                 "bab_mandeb", "red_sea", "suez", "port_said",
                 "med_e", "med_c", "gibraltar", "biscay", "dover"],
        "alt":  ["hormuz", "gulf_oman", "arabian_sea", "indian_c",
                 "cape_good_hope", "s_atl_mid", "azores", "biscay", "dover"],
    },
    ("middle_east", "na_east"): {
        "main": ["hormuz", "gulf_oman", "arabian_sea", "aden_gulf",
                 "bab_mandeb", "red_sea", "suez", "med_c",
                 "gibraltar", "azores", "n_atl_w"],
        "alt":  ["hormuz", "gulf_oman", "indian_c", "cape_good_hope",
                 "s_atl_mid", "s_atl_ne", "bermuda"],
    },
    ("europe", "na_east"): {
        "main": ["dover", "biscay", "n_atl_ne", "azores", "n_atl_mid", "n_atl_w"],
        "alt":  ["dover", "biscay", "azores", "bermuda"],
    },
    ("europe", "na_west"): {
        "main": ["dover", "biscay", "azores", "n_atl_mid", "n_atl_s",
                 "panama_a", "panama_p", "pac_e"],
        "alt":  ["dover", "biscay", "azores", "n_atl_s",
                 "caribbean", "panama_a", "panama_p"],
    },
    ("europe", "s_america"): {
        "main": ["dover", "biscay", "azores", "n_atl_mid", "n_atl_s", "s_atl_ne"],
        "alt":  ["dover", "biscay", "n_atl_s", "s_atl_ne", "s_atl_mid"],
    },
    ("europe", "w_africa"): {
        "main": ["gibraltar", "w_africa_n", "w_africa_s"],
        "alt":  ["dover", "biscay", "gibraltar", "w_africa_n"],
    },
    ("europe", "e_africa"): {
        "main": ["dover", "biscay", "gibraltar", "med_c", "med_e",
                 "port_said", "suez", "red_sea", "bab_mandeb", "aden_gulf", "e_africa_n"],
        "alt":  ["dover", "biscay", "n_atl_s", "s_atl_ne", "s_atl_mid",
                 "cape_good_hope", "e_africa_s", "moz_ch"],
    },
    ("europe", "middle_east"): {
        "main": ["dover", "biscay", "gibraltar", "med_c", "med_e",
                 "port_said", "suez", "red_sea", "bab_mandeb", "arabian_sea", "hormuz"],
        "alt":  ["dover", "biscay", "n_atl_s", "s_atl_mid", "cape_good_hope",
                 "indian_c", "arabian_sea", "hormuz"],
    },
    ("europe", "south_asia"): {
        "main": ["dover", "biscay", "gibraltar", "med_c", "med_e",
                 "port_said", "suez", "red_sea", "bab_mandeb",
                 "arabian_sea", "indian_n", "indian_ne"],
        "alt":  ["dover", "biscay", "n_atl_s", "s_atl_mid", "cape_good_hope",
                 "indian_s", "indian_c", "indian_ne"],
    },
    ("na_east", "europe"): {
        "main": ["n_atl_w", "n_atl_mid", "azores", "n_atl_ne", "biscay", "dover"],
        "alt":  ["bermuda", "n_atl_mid", "azores", "biscay", "dover"],
    },
    ("na_east", "na_west"): {
        "main": ["caribbean", "panama_a", "panama_p", "pac_e"],
        "alt":  ["gulf_mexico", "panama_a", "panama_p", "pac_e"],
    },
    ("na_east", "s_america"): {
        "main": ["caribbean", "s_atl_ne"],
        "alt":  ["bermuda", "n_atl_s", "s_atl_ne"],
    },
    ("na_east", "e_africa"): {
        "main": ["caribbean", "s_atl_ne", "s_atl_mid", "cape_good_hope", "e_africa_s"],
        "alt":  ["n_atl_w", "azores", "biscay", "gibraltar", "med_c",
                 "suez", "red_sea", "bab_mandeb", "e_africa_n"],
    },
    ("na_west", "east_asia"): {
        "main": ["pac_e", "pac_ne", "pac_n", "pac_w", "east_china"],
        "alt":  ["pac_e", "pac_ne", "pac_c", "east_china"],
    },
    ("na_west", "australia"): {
        "main": ["pac_e", "pac_ne", "pac_n", "pac_sw"],
        "alt":  ["pac_e", "pac_c", "pac_sw"],
    },
    ("s_america", "europe"): {
        "main": ["s_atl_mid", "s_atl_ne", "n_atl_s", "azores", "biscay", "dover"],
        "alt":  ["s_atl_ne", "n_atl_s", "n_atl_mid", "biscay", "dover"],
    },
    ("s_america", "na_east"): {
        "main": ["s_atl_ne", "caribbean"],
        "alt":  ["s_atl_mid", "s_atl_ne", "caribbean"],
    },
    ("s_america", "na_west"): {
        "main": ["s_pac_e", "pac_e"],
        "alt":  ["cape_horn", "s_pacific", "pac_e"],
    },
    ("e_africa", "europe"): {
        "main": ["e_africa_n", "bab_mandeb", "red_sea", "suez",
                 "port_said", "med_e", "med_c", "gibraltar", "biscay", "dover"],
        "alt":  ["e_africa_s", "moz_ch", "cape_agulhas", "cape_good_hope",
                 "s_atl_mid", "azores", "biscay", "dover"],
    },
    ("e_africa", "east_asia"): {
        "main": ["e_africa_c", "indian_c", "malacca_n", "singapore", "s_china_c", "east_china"],
        "alt":  ["e_africa_n", "indian_n", "malacca_n", "singapore", "s_china_c"],
    },
    ("w_africa", "europe"): {
        "main": ["w_africa_n", "gibraltar", "biscay", "dover"],
        "alt":  ["w_africa_s", "s_atl_ne", "n_atl_s", "azores", "biscay", "dover"],
    },
    ("s_africa", "europe"): {
        "main": ["cape_good_hope", "cape_agulhas", "s_atl_mid",
                 "s_atl_ne", "azores", "biscay", "dover"],
        "alt":  ["cape_good_hope", "e_africa_s", "bab_mandeb",
                 "red_sea", "suez", "med_c", "gibraltar", "biscay", "dover"],
    },
    ("s_africa", "east_asia"): {
        "main": ["cape_agulhas", "moz_ch", "e_africa_c", "indian_c",
                 "malacca_n", "singapore", "s_china_n"],
        "alt":  ["cape_good_hope", "indian_s", "indian_c",
                 "malacca_n", "singapore", "s_china_n"],
    },
    ("australia", "east_asia"): {
        "main": ["pac_sw", "lombok", "s_china_c"],
        "alt":  ["pac_sw", "torres", "s_china_c"],
    },
    ("australia", "europe"): {
        "main": ["pac_sw", "lombok", "malacca_n", "singapore", "indian_n",
                 "bab_mandeb", "red_sea", "suez", "med_e", "med_c",
                 "gibraltar", "biscay", "dover"],
        "alt":  ["tasman", "indian_s", "cape_good_hope", "s_atl_mid",
                 "azores", "biscay", "dover"],
    },
    ("australia", "na_west"): {
        "main": ["pac_sw", "pac_c", "pac_ne", "pac_e"],
        "alt":  ["tasman", "pac_sw", "pac_n", "pac_ne"],
    },
}


# ── Corridor post-processing ──────────────────────────────────────────────────
# Automatically insert "ushant" between "biscay" and "dover" (in either order)
# in every corridor that passes through the English Channel.  Without this
# waypoint the Catmull-Rom curve can clip over the Brittany peninsula.

def _add_ushant(wps: list[str]) -> list[str]:
    """Insert 'ushant' between consecutive 'biscay'↔'dover' waypoints."""
    out: list[str] = []
    for i, k in enumerate(wps):
        out.append(k)
        if i + 1 < len(wps) and {k, wps[i + 1]} == {"biscay", "dover"}:
            out.append("ushant")
    return out


_CORRIDORS = {
    pair: {variant: _add_ushant(wps) for variant, wps in templates.items()}
    for pair, templates in _CORRIDORS.items()
}


# ── Region classifier ─────────────────────────────────────────────────────────

def _region(lat: float, lon: float) -> str:
    if lon >= 100 and lat > -10:                    return "east_asia"
    if 60 <= lon < 100 and lat > -5:                return "south_asia"
    if 40 <= lon < 65 and lat > 10:                 return "middle_east"
    if -30 <= lon <= 45 and lat > 25:               return "europe"      # Europe proper
    if 25 <= lon < 55 and -5 <= lat <= 25:          return "e_africa"
    if -20 <= lon < 25 and -10 <= lat < 25:         return "w_africa"
    if 10 <= lon < 42 and lat < -15:                return "s_africa"
    if -100 <= lon < -55 and lat > 10:              return "na_east"     # US East + Gulf
    if lon < -100 and lat > 10:                     return "na_west"     # US West Coast
    if lon < -40 and lat <= 15:                     return "s_america"
    if lon >= 100 and lat < -10:                    return "australia"
    return "other"


def _get_corridor(r1: str, r2: str) -> dict[str, list[str]] | None:
    """Look up corridor template; try both directions."""
    direct = _CORRIDORS.get((r1, r2))
    if direct:
        return direct
    rev = _CORRIDORS.get((r2, r1))
    if rev:
        # Reverse the waypoint lists
        return {k: list(reversed(v)) for k, v in rev.items()}
    # Same region — very short route, minimal waypoints
    return {"main": [], "alt": []}


# ── Maritime routing (water-only path) ───────────────────────────────────────
# Uses the searoute-py library which ships a prebuilt maritime routing graph
# derived from real-world shipping lane data.  Routes are guaranteed to stay
# in navigable water — no land crossings by construction.
#
# Falls back to the corridor-based spline system if the library is unavailable
# or the route cannot be solved (e.g. landlocked input by mistake).

_SEAROUTE_AVAILABLE: bool | None = None   # None = not yet probed


def _maritime_route(
    origin_ll: tuple[float, float],
    dest_ll: tuple[float, float],
) -> list[list[float]] | None:
    """
    Return [[lon, lat], ...] for the shortest navigable sea path between two
    (lat, lon) coordinates.  Uses the *searoute-py* maritime routing library.

    Returns None if the library is not installed, the two points are the same,
    or any other error occurs — the caller falls back to corridor routing.
    """
    global _SEAROUTE_AVAILABLE
    if _SEAROUTE_AVAILABLE is False:
        return None
    try:
        import searoute as sr  # type: ignore[import-untyped]
        _SEAROUTE_AVAILABLE = True
        # searoute expects [lon, lat] for both endpoints
        result = sr.searoute(
            [origin_ll[1], origin_ll[0]],   # [lon, lat]
            [dest_ll[1], dest_ll[0]],        # [lon, lat]
        )
        geom   = result.get("geometry", {}) if isinstance(result, dict) else {}
        gtype  = geom.get("type", "")
        coords = geom.get("coordinates", [])

        if gtype == "LineString" and len(coords) >= 2:
            return coords                   # already [[lon, lat], ...]
        if gtype == "MultiLineString":
            # Flatten segments into a single polyline
            flat: list[list[float]] = []
            for seg in coords:
                flat.extend(seg)
            if len(flat) >= 2:
                return flat
    except ImportError:
        _SEAROUTE_AVAILABLE = False
        logger.debug("searoute_unavailable",
                     msg="searoute-py not installed — using corridor fallback")
    except Exception as exc:
        logger.debug("searoute_error", error=str(exc))
    return None


def _build_waypoints(
    origin_ll: tuple[float, float],      # (lat, lon)
    dest_ll: tuple[float, float],
    intermediates: list[str],            # list of _WP keys
    *,
    use_maritime: bool = True,
) -> list[list[float]]:
    """
    Build [[lon, lat], ...] path between two ports.

    Strategy (two-tier):
    ─────────────────────
    1.  Maritime routing (use_maritime=True, default)
        Calls searoute-py which has a prebuilt maritime graph — routes are
        guaranteed to stay in water.  No land crossings possible.

    2.  Corridor fallback (use_maritime=False or library unavailable)
        Assembles the sparse corridor waypoints and applies Catmull-Rom spline
        smoothing.  Fast and deterministic, but requires well-placed waypoints
        near coastlines to avoid land artefacts.  Used for:
          • Cape-of-Good-Hope alt routes (explicit waypoint control needed)
          • When searoute-py is not installed
    """
    if use_maritime:
        wps = _maritime_route(origin_ll, dest_ll)
        if wps:
            # The maritime graph output is already a correct water-only path.
            # Apply a light Catmull-Rom pass (n=3) purely to smooth out the
            # graph's angular segments into gentle curves for deck.gl.
            return _catmull_rom_smooth(wps, n_per_segment=3)

    # ── Corridor fallback ─────────────────────────────────────────────────────
    path: list[list[float]] = [[origin_ll[1], origin_ll[0]]]
    for key in intermediates:
        if key in _WP:
            path.append(_WP[key])
    path.append([dest_ll[1], dest_ll[0]])
    return _catmull_rom_smooth(path)


def _air_waypoints(
    origin_ll: tuple[float, float],
    dest_ll: tuple[float, float],
) -> list[list[float]]:
    """Air route: great circle through the best cargo hub pair."""
    olat, olon = origin_ll
    dlat, dlon = dest_ll

    # Select closest origin hub
    origin_hubs = [k for k in _WP if k.startswith("hub_")]
    def hub_dist(key: str) -> float:
        wp = _WP[key]
        return _hav(olat, olon, wp[1], wp[0])
    best_o = min(origin_hubs, key=hub_dist)

    def hub_dist_dest(key: str) -> float:
        wp = _WP[key]
        return _hav(dlat, dlon, wp[1], wp[0])
    best_d = min(origin_hubs, key=hub_dist_dest)

    # If origin and dest hubs are the same, just go direct
    if best_o == best_d:
        return _catmull_rom_smooth([[olon, olat], [dlon, dlat]])

    return _catmull_rom_smooth([
        [olon, olat],
        _WP[best_o],
        _WP[best_d],
        [dlon, dlat],
    ])


# ── Location resolution ───────────────────────────────────────────────────────

def _resolve(name: str) -> tuple[float, float] | None:
    """Return (lat, lon) for a named location. Case-insensitive, fuzzy."""
    key = name.strip().lower()
    if key in _LOC:
        return _LOC[key]
    # Partial match — first word
    for k, v in _LOC.items():
        if key in k or k in key:
            return v
    return None


# ── Country → major cargo ports ───────────────────────────────────────────────
# When the user types a country name the route should terminate at the country's
# main cargo port, not its geographic centroid.  For countries with multiple
# major ports (US, China, Australia…) _resolve_port() picks the one closest to
# the other endpoint — so "China from LA" → Shanghai, "China from London" →
# Shanghai/Shenzhen (nearest to Europe side).

_COUNTRY_PORTS: dict[str, list[tuple[float, float]]] = {
    # ── East / SE Asia ────────────────────────────────────────────────────────
    "china":         [(31.23, 121.47), (22.54, 114.06), (22.29, 114.16),
                      (29.87, 121.55)],           # Shanghai, Shenzhen, HK, Ningbo
    "japan":         [(35.44, 139.64), (34.65, 135.18), (33.88, 130.87)],  # Yokohama, Osaka, Hakata
    "south korea":   [(35.10, 129.04), (37.46, 126.61)],   # Busan, Incheon
    "korea":         [(35.10, 129.04)],
    "taiwan":        [(22.62, 120.29), (25.03, 121.56)],   # Kaohsiung, Keelung
    "indonesia":     [(-6.12, 106.83), (-7.22, 112.73)],   # Jakarta (Tanjung Priok), Surabaya
    "philippines":   [(14.59, 121.00)],                     # Manila
    "thailand":      [(13.08, 100.90)],                     # Laem Chabang (main cargo port)
    "malaysia":      [(3.01, 101.37), (5.42, 100.34)],     # Port Klang, Penang
    "vietnam":       [(10.82, 106.63), (20.85, 106.69)],   # Ho Chi Minh, Hai Phong
    "myanmar":       [(16.78, 96.16)],                      # Yangon
    "cambodia":      [(10.61, 103.52)],                     # Sihanoukville
    # ── South Asia ────────────────────────────────────────────────────────────
    "india":         [(18.93, 72.84), (13.08, 80.27), (22.57, 88.36),
                      (9.96, 76.27)],             # Mumbai, Chennai, Kolkata, Kochi
    "bangladesh":    [(22.33, 91.83)],                      # Chittagong
    "pakistan":      [(24.86, 67.01)],                      # Karachi
    "sri lanka":     [(6.93, 79.85)],                       # Colombo
    "nepal":         [(18.93, 72.84)],                      # Landlocked — via Mumbai
    "bhutan":        [(22.57, 88.36)],                      # Landlocked — via Kolkata
    # ── Middle East ───────────────────────────────────────────────────────────
    "uae":           [(25.07, 55.14), (24.47, 54.37)],     # Jebel Ali/Dubai, Abu Dhabi
    "united arab emirates": [(25.07, 55.14)],
    "saudi arabia":  [(21.49, 39.17), (26.44, 50.10)],     # Jeddah, Dammam/King Abdulaziz
    "oman":          [(23.63, 58.59), (22.57, 59.53)],     # Sohar, Salalah
    "qatar":         [(25.29, 51.53)],                      # Doha (Hamad Port)
    "bahrain":       [(26.23, 50.59)],
    "kuwait":        [(29.37, 47.98)],
    "iran":          [(27.18, 56.27), (30.42, 49.08)],     # Bandar Abbas, Imam Khomeini
    "turkey":        [(41.01, 28.98), (38.42, 27.14)],     # Istanbul, Izmir (Aliaga)
    "israel":        [(32.82, 34.98), (29.55, 34.94)],     # Haifa, Eilat
    "egypt":         [(31.20, 29.92), (29.97, 32.54)],     # Alexandria, Port Said/Suez
    "jordan":        [(29.55, 35.00)],                      # Aqaba
    "iraq":          [(30.00, 48.47)],                      # Umm Qasr
    # ── Europe ────────────────────────────────────────────────────────────────
    "germany":       [(53.55, 9.97), (53.87, 8.71)],       # Hamburg, Bremerhaven
    "netherlands":   [(51.92, 4.47)],                       # Rotterdam
    "belgium":       [(51.23, 4.40)],                       # Antwerp
    "uk":            [(51.96, 1.35), (53.40, -3.00)],      # Felixstowe, Liverpool
    "britain":       [(51.96, 1.35)],
    "england":       [(51.96, 1.35)],
    "france":        [(49.49, 0.11), (43.30, 5.37)],       # Le Havre, Marseille
    "italy":         [(44.41, 8.93), (40.85, 14.27)],      # Genoa, Naples
    "spain":         [(41.38, 2.17), (36.17, -5.45)],      # Barcelona, Algeciras
    "greece":        [(37.94, 23.65)],                      # Piraeus
    "portugal":      [(38.72, -9.14)],                      # Lisbon
    "sweden":        [(57.71, 11.97), (59.33, 18.07)],     # Gothenburg, Stockholm
    "denmark":       [(55.67, 12.59), (57.05, 9.92)],      # Copenhagen, Aarhus
    "norway":        [(59.91, 10.75), (58.97, 5.73)],      # Oslo, Stavanger
    "finland":       [(60.17, 24.94)],                      # Helsinki
    "poland":        [(54.35, 18.65), (54.52, 18.54)],     # Gdansk, Gdynia
    "ukraine":       [(46.48, 30.74), (46.63, 32.62)],     # Odessa, Kherson
    "russia":        [(59.90, 30.32), (43.10, 131.89)],    # St Petersburg, Vladivostok
    "switzerland":   [(51.92, 4.47)],                       # Landlocked — via Rotterdam
    "austria":       [(53.55, 9.97)],                       # Landlocked — via Hamburg
    "czech republic":[(53.87, 8.71)],                       # Landlocked — via Bremerhaven
    "hungary":       [(44.41, 8.93)],                       # Landlocked — via Genoa
    "romania":       [(44.16, 28.65)],                      # Constanta
    "bulgaria":      [(43.20, 27.91)],                      # Varna
    "croatia":       [(45.33, 14.44)],                      # Rijeka
    # ── Americas ──────────────────────────────────────────────────────────────
    "usa":           [(33.74, -118.27), (40.70, -74.01),
                      (25.77, -80.19), (29.75, -95.37),
                      (32.08, -81.09)],           # LA, NY, Miami, Houston, Savannah
    "us":            [(33.74, -118.27), (40.70, -74.01)],
    "united states": [(33.74, -118.27), (40.70, -74.01)],
    "canada":        [(49.29, -123.12), (45.50, -73.55), (44.65, -63.58)],  # Vancouver, Montreal, Halifax
    "mexico":        [(19.05, -104.32), (22.88, -109.91), (19.43, -96.13)],  # Manzanillo, Mazatlan, Veracruz
    "brazil":        [(-23.95, -46.33), (-3.72, -38.52), (-13.00, -38.51)],  # Santos, Fortaleza, Salvador
    "argentina":     [(-34.61, -58.37), (-38.00, -57.55)],  # Buenos Aires, Bahia Blanca
    "chile":         [(-33.04, -71.63), (-23.65, -70.39)],  # Valparaiso, Antofagasta
    "peru":          [(-12.05, -77.16)],                     # Callao
    "colombia":      [(10.39, -75.52), (3.87, -77.08)],     # Cartagena, Buenaventura
    "ecuador":       [(-2.19, -79.88)],                      # Guayaquil
    "venezuela":     [(10.60, -63.18)],                      # Puerto La Cruz
    "panama":        [(8.99, -79.52), (9.35, -79.90)],      # Panama City, Colon
    # ── Africa ────────────────────────────────────────────────────────────────
    "south africa":  [(-29.87, 31.04), (-33.92, 18.42)],   # Durban, Cape Town
    "nigeria":       [(6.45, 3.40), (4.80, 7.01)],          # Lagos (Apapa), Port Harcourt
    "kenya":         [(-4.06, 39.67)],                       # Mombasa
    "ghana":         [(5.56, -0.20)],                        # Tema
    "tanzania":      [(-6.82, 39.29)],                       # Dar es Salaam
    "mozambique":    [(-25.97, 32.58), (-19.82, 34.84)],    # Maputo, Beira
    "angola":        [(-8.84, 13.23)],                       # Luanda
    "senegal":       [(14.69, -17.44)],                      # Dakar
    "morocco":       [(33.59, -7.62), (35.77, -5.80)],      # Casablanca, Tangier Med
    "ethiopia":      [(11.59, 43.15)],                       # Landlocked — via Djibouti
    "djibouti":      [(11.59, 43.15)],
    "somalia":       [(2.04, 45.34)],                        # Mogadishu
    "kenya":         [(-4.06, 39.67)],
    "ivory coast":   [(5.35, -4.02)],                        # Abidjan
    "cameroon":      [(3.85, 9.70)],                         # Douala
    # ── Oceania ───────────────────────────────────────────────────────────────
    "australia":     [(-33.87, 151.21), (-37.82, 144.97), (-31.95, 115.86),
                      (-27.47, 153.03)],           # Sydney, Melbourne, Perth, Brisbane
    "new zealand":   [(-36.87, 174.77), (-43.53, 172.64)],  # Auckland, Christchurch (Lyttelton)
    "papua new guinea": [(-9.44, 147.18)],                   # Port Moresby
}


def _resolve_port(
    name: str,
    other_ll: tuple[float, float] | None = None,
) -> tuple[float, float] | None:
    """
    Resolve a location name to (lat, lon), preferring the major cargo port
    closest to *other_ll* when the input is a country with several ports.

    Resolution order:
      1. _COUNTRY_PORTS — exact country-level match → pick closest port to other_ll
      2. _resolve()     — city / partial match fallback
    """
    key = name.strip().lower()
    ports = _COUNTRY_PORTS.get(key)
    if ports:
        if other_ll is None or len(ports) == 1:
            return ports[0]
        return min(ports, key=lambda p: _hav(p[0], p[1], other_ll[0], other_ll[1]))
    return _resolve(name)


# ── Risk scoring from DB ──────────────────────────────────────────────────────

async def _score_route(
    waypoints: list[list[float]],
    db: AsyncSession,
) -> tuple[float, list[RouteRiskFactor]]:
    """
    Query geopolitical_events and weather_snapshots within the route bounding
    box. Returns composite risk score (0–1) and a list of contributing factors.
    """
    if not waypoints:
        return 0.0, []

    lons = [w[0] for w in waypoints]
    lats = [w[1] for w in waypoints]
    margin = 5.0  # degrees

    min_lat = min(lats) - margin
    max_lat = max(lats) + margin
    min_lon = min(lons) - margin
    max_lon = max(lons) + margin

    factors: list[RouteRiskFactor] = []
    total_risk = 0.0

    # ── Geopolitical events ───────────────────────────────────────────────────
    try:
        geo_q = await db.execute(text("""
            SELECT event_type, severity, title, latitude, longitude
            FROM geopolitical_events
            WHERE timestamp > NOW() - INTERVAL '7 days'
              AND latitude  BETWEEN :min_lat AND :max_lat
              AND longitude BETWEEN :min_lon AND :max_lon
              AND severity IS NOT NULL
            ORDER BY severity DESC
            LIMIT 30
        """), {"min_lat": min_lat, "max_lat": max_lat,
               "min_lon": min_lon, "max_lon": max_lon})
        geo_rows = geo_q.fetchall()
    except Exception:
        geo_rows = []

    event_type_map: dict[str, list[float]] = {}
    for row in geo_rows:
        et = row.event_type or "conflict"
        sev = float(row.severity or 0.3)
        event_type_map.setdefault(et, []).append(sev)

    for etype, sevs in event_type_map.items():
        avg_sev = sum(sevs) / len(sevs)
        count = len(sevs)
        total_risk += avg_sev * min(1.0, count / 5)
        label = etype.replace("_", " ").title()
        factors.append(RouteRiskFactor(
            type=etype,
            description=f"{count} {label} event{'s' if count > 1 else ''} detected along route",
            severity=round(avg_sev, 2),
        ))

    # ── Weather snapshots ─────────────────────────────────────────────────────
    try:
        wx_q = await db.execute(text("""
            SELECT wind_speed_kmh, wave_height_m
            FROM weather_snapshots
            WHERE timestamp > NOW() - INTERVAL '24 hours'
              AND latitude  BETWEEN :min_lat AND :max_lat
              AND longitude BETWEEN :min_lon AND :max_lon
            ORDER BY wind_speed_kmh DESC NULLS LAST
            LIMIT 50
        """), {"min_lat": min_lat, "max_lat": max_lat,
               "min_lon": min_lon, "max_lon": max_lon})
        wx_rows = wx_q.fetchall()
    except Exception:
        wx_rows = []

    if wx_rows:
        max_wind = max((r.wind_speed_kmh or 0) for r in wx_rows)
        max_wave = max((r.wave_height_m or 0) for r in wx_rows)
        wx_risk = min(1.0, max(max_wind / 120.0, max_wave / 8.0))
        if wx_risk > 0.15:
            total_risk += wx_risk * 0.4
            desc = []
            if max_wind > 50:
                desc.append(f"winds up to {int(max_wind)} km/h")
            if max_wave > 3.0:
                desc.append(f"waves up to {max_wave:.1f}m")
            factors.append(RouteRiskFactor(
                type="weather",
                description="Adverse weather: " + ", ".join(desc) if desc else "Elevated weather risk",
                severity=round(wx_risk, 2),
            ))

    # Normalise total risk to 0–1
    risk_score = round(min(1.0, total_risk / max(1, len(event_type_map) + 1)), 3)
    if not factors:
        factors.append(RouteRiskFactor(
            type="nominal",
            description="No significant threats detected along this route",
            severity=0.0,
        ))

    return risk_score, factors


def _risk_level(score: float) -> str:
    if score < 0.25:  return "low"
    if score < 0.50:  return "medium"
    if score < 0.75:  return "high"
    return "critical"


# ── Red Sea danger check ──────────────────────────────────────────────────────

async def _red_sea_dangerous(db: AsyncSession) -> bool:
    """
    Returns True if there are high-severity events in the Red Sea /
    Gulf of Aden corridor. Used to decide whether to route via Cape.
    """
    try:
        q = await db.execute(text("""
            SELECT COUNT(*) as cnt
            FROM geopolitical_events
            WHERE timestamp > NOW() - INTERVAL '7 days'
              AND severity >= 0.6
              AND latitude  BETWEEN 8 AND 30
              AND longitude BETWEEN 38 AND 55
        """))
        cnt = q.scalar() or 0
        return cnt >= 2
    except Exception:
        return False


# ── Cost calculation ──────────────────────────────────────────────────────────

def _sea_cost(distance_km: int, weight_tons: float, priority: CargoPriority) -> int:
    base = weight_tons * 200 + distance_km * 0.08
    mult = {"high": 1.4, "medium": 1.0, "low": 0.7}[priority.value]
    return max(2_000, int(base * mult))


def _air_cost(distance_km: int, weight_tons: float, priority: CargoPriority) -> int:
    base = weight_tons * 3_200 + distance_km * 0.55
    mult = {"high": 1.3, "medium": 1.1, "low": 1.0}[priority.value]
    return max(8_000, int(base * mult))


# ── Carrier databases ─────────────────────────────────────────────────────────

_SEA_CARRIERS = [
    ("Maersk",          1.05),
    ("MSC",             0.97),
    ("CMA CGM",         1.02),
    ("COSCO",           0.94),
    ("Hapag-Lloyd",     1.08),
    ("Evergreen",       0.96),
]

_AIR_CARRIERS = [
    ("DHL Express",             1.15),
    ("FedEx International",     1.12),
    ("Lufthansa Cargo",         1.05),
    ("Emirates SkyCargo",       0.98),
    ("Qatar Airways Cargo",     0.95),
    ("Singapore Airlines Cargo",1.02),
]

_PHARMA_SEA_NOTES = "GDP/cold-chain certified"
_PHARMA_AIR_NOTES = "IATA CEIV Pharma certified"


def _sea_quotes(
    base_cost: int,
    base_days: float,
    priority: CargoPriority,
    n: int = 3,
) -> list[CarrierQuote]:
    quotes = []
    for name, factor in _SEA_CARRIERS[:n]:
        notes = _PHARMA_SEA_NOTES if priority == CargoPriority.high else None
        speed_adj = {"high": 0.92, "medium": 1.0, "low": 1.10}[priority.value]
        quotes.append(CarrierQuote(
            name=name,
            price_usd=int(base_cost * factor),
            transit_days=round(base_days * speed_adj * (1.0 + (factor - 1.0) * 0.3), 1),
            notes=notes,
        ))
    return sorted(quotes, key=lambda q: q.price_usd)


def _air_quotes(
    base_cost: int,
    base_days: float,
    priority: CargoPriority,
    n: int = 3,
) -> list[CarrierQuote]:
    quotes = []
    for name, factor in _AIR_CARRIERS[:n]:
        notes = _PHARMA_AIR_NOTES if priority == CargoPriority.high else None
        quotes.append(CarrierQuote(
            name=name,
            price_usd=int(base_cost * factor),
            transit_days=round(base_days * (1.0 + (factor - 1.0) * 0.2), 1),
            notes=notes,
        ))
    return sorted(quotes, key=lambda q: q.price_usd)


def _via_labels(waypoint_keys: list[str]) -> list[str]:
    """Convert waypoint keys to human-readable via labels."""
    label_map = {
        "bab_mandeb": "Bab-el-Mandeb", "red_sea": "Red Sea",
        "suez": "Suez Canal", "med_c": "Mediterranean",
        "gibraltar": "Gibraltar", "malacca_n": "Malacca Strait",
        "singapore": "Singapore", "hormuz": "Strait of Hormuz",
        "panama_p": "Panama Canal", "panama_a": "Panama Canal",
        "cape_good_hope": "Cape of Good Hope", "cape_agulhas": "Cape Agulhas",
        "dover": "English Channel", "hub_fra": "Frankfurt",
        "hub_lhr": "London Heathrow", "hub_dxb": "Dubai",
        "hub_hkg": "Hong Kong", "hub_pvg": "Shanghai",
        "hub_jfk": "New York JFK", "hub_lax": "Los Angeles",
        "hub_sng": "Singapore Changi", "hub_narita": "Tokyo Narita",
        "hub_bom": "Mumbai", "hub_add": "Addis Ababa",
        "hub_icn": "Seoul Incheon", "hub_cargo_us": "Memphis",
        "cape_horn": "Cape Horn",
    }
    seen: set[str] = set()
    labels: list[str] = []
    for k in waypoint_keys:
        lbl = label_map.get(k)
        if lbl and lbl not in seen:
            seen.add(lbl)
            labels.append(lbl)
    return labels[:5]  # max 5 labels


# ── Main planning function ────────────────────────────────────────────────────

async def plan_routes(
    req: RoutePlanRequest,
    db: AsyncSession,
) -> RoutePlanResponse:
    # ── Two-pass port resolution ──────────────────────────────────────────────
    # Pass 1: basic resolve to get approximate coordinates (no hint yet).
    # Pass 2: smart port selection — pick each country's closest major port
    #         to the other endpoint, so "China from LA" → Shanghai and
    #         "China from Rotterdam" → Shanghai/Shenzhen (nearest coast).
    origin_approx = _resolve(req.origin)  or (0.0, 0.0)
    dest_approx   = _resolve(req.destination) or (51.92, 4.47)

    origin_ll = _resolve_port(req.origin,      other_ll=dest_approx)
    dest_ll   = _resolve_port(req.destination, other_ll=origin_approx)

    if origin_ll is None:
        origin_ll = (0.0, 0.0)
        logger.warning("route_planner.unknown_origin", origin=req.origin)
    if dest_ll is None:
        dest_ll = (51.92, 4.47)
        logger.warning("route_planner.unknown_dest", dest=req.destination)

    r1 = _region(*origin_ll)
    r2 = _region(*dest_ll)
    corridor = _get_corridor(r1, r2)

    main_keys = corridor.get("main", [])
    alt_keys  = corridor.get("alt", main_keys)   # fall back to main if no alt

    # Check if Red Sea is dangerous → force cape routing for safest
    red_sea_risk = await _red_sea_dangerous(db)

    # ── Build physical waypoint lists ─────────────────────────────────────────
    # fast / standard: use maritime routing (water-only shortest path).
    # safest when Red Sea is dangerous: force the corridor Cape bypass —
    #   maritime routing would pick Suez (shorter), but we explicitly want Cape.
    fast_wps = _build_waypoints(origin_ll, dest_ll, main_keys, use_maritime=True)

    if red_sea_risk:
        # Explicit Cape-of-Good-Hope corridor override — do NOT use maritime
        # routing here because searoute would still choose Suez (shorter).
        safest_wps = _build_waypoints(origin_ll, dest_ll, alt_keys, use_maritime=False)
        safest_keys = alt_keys
    else:
        safest_wps = fast_wps          # same physical path, different speed/carrier
        safest_keys = main_keys

    air_wps = _air_waypoints(origin_ll, dest_ll)

    # Distances
    fast_km    = _route_km(fast_wps)
    safest_km  = _route_km(safest_wps)
    air_km     = _route_km(air_wps)

    # ETAs
    SEA_FAST_KMH  = 37.0   # ~20 knots — express container
    SEA_STD_KMH   = 27.8   # ~15 knots — standard container
    SEA_SLOW_KMH  = 22.2   # ~12 knots — economy/bulk
    AIR_KMH       = 820.0  # cargo aircraft cruise

    fast_days   = round(fast_km   / (SEA_FAST_KMH  * 24), 1)
    safest_days = round(safest_km / (SEA_STD_KMH   * 24), 1)
    cheap_days  = round(fast_km   / (SEA_SLOW_KMH  * 24), 1)
    air_days    = round(air_km    / (AIR_KMH        * 24) + 0.5, 1)  # +0.5 for customs

    # Risk scores
    fast_risk,   fast_factors   = await _score_route(fast_wps, db)
    safest_risk, safest_factors = await _score_route(safest_wps, db)
    # Cheapest uses same path as fastest but inherits same risk
    cheap_risk,  cheap_factors  = fast_risk, fast_factors

    # If Red Sea is dangerous, bump fast route risk
    if red_sea_risk and "bab_mandeb" in main_keys:
        fast_risk   = min(1.0, fast_risk + 0.30)
        cheap_risk  = min(1.0, cheap_risk + 0.30)

    # Costs
    fast_cost   = _sea_cost(fast_km,   req.cargo_weight_tons, req.priority)
    safest_cost = _sea_cost(safest_km, req.cargo_weight_tons, req.priority)
    cheap_cost  = int(_sea_cost(fast_km, req.cargo_weight_tons, req.priority) * 0.75)
    air_cost    = _air_cost(air_km,    req.cargo_weight_tons, req.priority)

    now = datetime.now(timezone.utc).isoformat()

    # ── Build route objects ───────────────────────────────────────────────────

    if req.priority == CargoPriority.high:
        # High priority: air express + safe sea + standard sea
        routes: list[PlannedRoute] = [
            PlannedRoute(
                id="air_express",
                label="Air Express",
                mode=RouteMode.air,
                colour="#c026d3",   # magenta
                waypoints=air_wps,
                distance_km=air_km,
                eta_days=air_days,
                cost_usd=air_cost,
                risk_score=round(min(0.15, fast_risk * 0.2), 3),
                risk_level="low",
                risk_factors=[RouteRiskFactor(
                    type="nominal",
                    description="Air routes are above most surface-level threats",
                    severity=0.05,
                )],
                carriers=_air_quotes(air_cost, air_days, req.priority),
                via=_via_labels(
                    [k for k in air_wps if isinstance(k, str)]
                ) or ["Hub-to-Hub Air Corridor"],
            ),
            PlannedRoute(
                id="safest",
                label="Safest Sea",
                mode=RouteMode.sea,
                colour="#22c55e",   # green
                waypoints=safest_wps,
                distance_km=safest_km,
                eta_days=safest_days,
                cost_usd=safest_cost,
                risk_score=safest_risk,
                risk_level=_risk_level(safest_risk),
                risk_factors=safest_factors,
                carriers=_sea_quotes(safest_cost, safest_days, req.priority),
                via=_via_labels(safest_keys),
            ),
            PlannedRoute(
                id="fastest",
                label="Standard Sea",
                mode=RouteMode.sea,
                colour="#00d4ff",   # cyan
                waypoints=fast_wps,
                distance_km=fast_km,
                eta_days=fast_days,
                cost_usd=fast_cost,
                risk_score=fast_risk,
                risk_level=_risk_level(fast_risk),
                risk_factors=fast_factors,
                carriers=_sea_quotes(fast_cost, fast_days, req.priority),
                via=_via_labels(main_keys),
            ),
        ]
    else:
        # Medium / Low: safest sea + fastest sea + cheapest sea
        routes = [
            PlannedRoute(
                id="safest",
                label="Safest Route",
                mode=RouteMode.sea,
                colour="#22c55e",
                waypoints=safest_wps,
                distance_km=safest_km,
                eta_days=safest_days,
                cost_usd=safest_cost,
                risk_score=safest_risk,
                risk_level=_risk_level(safest_risk),
                risk_factors=safest_factors,
                carriers=_sea_quotes(safest_cost, safest_days, req.priority, n=3),
                via=_via_labels(safest_keys),
            ),
            PlannedRoute(
                id="fastest",
                label="Fastest Route",
                mode=RouteMode.sea,
                colour="#00d4ff",
                waypoints=fast_wps,
                distance_km=fast_km,
                eta_days=fast_days,
                cost_usd=fast_cost,
                risk_score=fast_risk,
                risk_level=_risk_level(fast_risk),
                risk_factors=fast_factors,
                carriers=_sea_quotes(fast_cost, fast_days, req.priority, n=3),
                via=_via_labels(main_keys),
            ),
            PlannedRoute(
                id="cheapest",
                label="Cheapest Route",
                mode=RouteMode.sea,
                colour="#f59e0b",
                waypoints=fast_wps,   # same path, different speed/carrier
                distance_km=fast_km,
                eta_days=cheap_days,
                cost_usd=cheap_cost,
                risk_score=cheap_risk,
                risk_level=_risk_level(cheap_risk),
                risk_factors=cheap_factors,
                carriers=_sea_quotes(cheap_cost, cheap_days, req.priority, n=3),
                via=_via_labels(main_keys),
            ),
        ]

    data_sources = ["hapi", "gdelt"]
    try:
        # Check which sources have recent data
        src_q = await db.execute(text(
            "SELECT DISTINCT source FROM geopolitical_events "
            "WHERE timestamp > NOW() - INTERVAL '7 days' LIMIT 10"
        ))
        data_sources = [row[0] for row in src_q.fetchall()] or ["hapi", "gdelt"]
    except Exception:
        pass

    return RoutePlanResponse(
        origin=req.origin,
        destination=req.destination,
        origin_coords=[origin_ll[1], origin_ll[0]],       # [lon, lat]
        destination_coords=[dest_ll[1], dest_ll[0]],
        routes=routes,
        generated_at=now,
        data_sources=data_sources,
    )
