"""
Route intelligence endpoints.

POST /api/v1/routes/plan
  Full route planning: generates 3 candidate routes between any two ports /
  cities, scored against live geopolitical events, weather, and natural
  disaster data. Returns waypoints, ETAs, costs, and carrier quotes.

GET /api/v1/routes/risk
  Proxies to the ML microservice for real-time route risk scoring.

GET /api/v1/routes/eta
  Proxies to the ML microservice for voyage ETA estimation.
"""
from __future__ import annotations

from typing import Any

import httpx
import structlog
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import verify_api_key
from app.schemas.route_plan import RoutePlanRequest, RoutePlanResponse

logger = structlog.get_logger()
router = APIRouter()
settings = get_settings()


# ── Route Planner ─────────────────────────────────────────────────────────────

@router.post("/plan", response_model=RoutePlanResponse, dependencies=[Depends(verify_api_key)])
async def plan_route(
    body: RoutePlanRequest,
    db: AsyncSession = Depends(get_db),
) -> RoutePlanResponse:
    """
    Generate 3 candidate routes between origin and destination.

    Scores each route against live geopolitical events (HAPI, GDELT, USGS),
    weather data, and natural disasters. Returns waypoints for map rendering,
    ETAs, cost estimates, and carrier quotes.

    Priority levels:
    - **high** (pharma/medicine): Air express + safest sea + standard sea
    - **medium/low**: Safest sea + fastest sea + cheapest sea
    """
    from app.services.route_planner import plan_routes
    try:
        result = await plan_routes(body, db)
        logger.info("routes.plan", origin=body.origin, dest=body.destination,
                    priority=body.priority, routes=len(result.routes))
        return result
    except Exception as exc:
        logger.error("routes.plan.error", error=str(exc))
        raise HTTPException(status_code=500, detail=f"Route planning failed: {exc}")

# Shared httpx client — reused across requests (connection pooling)
_ML_CLIENT: httpx.AsyncClient | None = None


def _get_ml_client() -> httpx.AsyncClient:
    global _ML_CLIENT
    if _ML_CLIENT is None or _ML_CLIENT.is_closed:
        _ML_CLIENT = httpx.AsyncClient(
            base_url=settings.ml_service_url,
            timeout=30.0,
        )
    return _ML_CLIENT


@router.get("/risk", dependencies=[Depends(verify_api_key)])
async def route_risk(
    origin_lat: float = Query(..., ge=-90,  le=90,  description="Departure latitude"),
    origin_lon: float = Query(..., ge=-180, le=180, description="Departure longitude"),
    dest_lat:   float = Query(..., ge=-90,  le=90,  description="Arrival latitude"),
    dest_lon:   float = Query(..., ge=-180, le=180, description="Arrival longitude"),
    waypoints:  int   = Query(default=10,  ge=2,   le=30,
                              description="Number of waypoints to score along route"),
) -> dict[str, Any]:
    """
    Score the geopolitical and weather risk of a maritime route.

    Queries the last 7 days of geopolitical events and 6 hours of weather data
    near each waypoint interpolated along the great-circle route. Returns a
    risk score (0–1), risk level (low/medium/high/critical), contributing
    factors, and a plain-language recommendation.

    Proxies to the ML microservice. Returns a degraded stub if ML is down.
    """
    try:
        resp = await _get_ml_client().post("/predict/route-risk", json={
            "origin_lat": origin_lat,
            "origin_lon": origin_lon,
            "dest_lat":   dest_lat,
            "dest_lon":   dest_lon,
            "waypoints":  waypoints,
        })
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPStatusError as exc:
        logger.error("routes.risk.ml_error", status=exc.response.status_code)
        raise HTTPException(status_code=502, detail="ML service returned an error")
    except (httpx.RequestError, httpx.TimeoutException) as exc:
        # ML service is down — return a degraded response rather than 500
        logger.warning("routes.risk.ml_unavailable", error=str(exc))
        return {
            "risk_score": None,
            "risk_level": "unknown",
            "confidence": 0.0,
            "factors": [],
            "note": "ML service unavailable — risk scoring temporarily offline",
            "recommendation": "Unable to score route. Manual assessment required.",
        }


@router.get("/eta", dependencies=[Depends(verify_api_key)])
async def route_eta(
    origin_lat:  float        = Query(..., ge=-90,  le=90),
    origin_lon:  float        = Query(..., ge=-180, le=180),
    dest_lat:    float        = Query(..., ge=-90,  le=90),
    dest_lon:    float        = Query(..., ge=-180, le=180),
    vessel_type: str  | None  = Query(default=None,
                                      description="container, tanker, bulk, cargo"),
    speed_knots: float | None = Query(default=None, ge=1, le=40,
                                      description="Override vessel speed"),
    risk_score:  float | None = Query(default=None, ge=0, le=1,
                                      description="Route risk score for weather penalty"),
) -> dict[str, Any]:
    """
    Estimate the voyage time between two coordinates.

    Uses haversine distance divided by vessel speed. When a risk_score is
    provided, adds a weather delay penalty (up to +35% on critical routes).

    Returns central estimate and an uncertainty band (±15–25%).
    Proxies to the ML microservice. Returns a degraded stub if ML is down.
    """
    try:
        resp = await _get_ml_client().post("/predict/eta", json={
            "origin_lat":  origin_lat,
            "origin_lon":  origin_lon,
            "dest_lat":    dest_lat,
            "dest_lon":    dest_lon,
            "vessel_type": vessel_type,
            "speed_knots": speed_knots,
            "risk_score":  risk_score,
        })
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPStatusError as exc:
        logger.error("routes.eta.ml_error", status=exc.response.status_code)
        raise HTTPException(status_code=502, detail="ML service returned an error")
    except (httpx.RequestError, httpx.TimeoutException) as exc:
        logger.warning("routes.eta.ml_unavailable", error=str(exc))
        return {
            "estimated_hours": None,
            "note": "ML service unavailable — ETA estimation temporarily offline",
        }
