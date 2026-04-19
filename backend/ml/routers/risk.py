"""
Route risk scoring endpoint.

POST /predict/route-risk
  Body: { origin_lat, origin_lon, dest_lat, dest_lon }
  Returns: RouteRiskResult scored from live geopolitical + weather data
"""
from __future__ import annotations

from typing import Any

import mlflow
import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from ml.features.geo import Point, interpolate_waypoints
from ml.models.route_risk import RouteRiskModel

logger = structlog.get_logger()
router = APIRouter()

MLFLOW_EXPERIMENT = "route-risk-v1"


class RouteRiskRequest(BaseModel):
    origin_lat: float = Field(..., ge=-90, le=90,  description="Departure latitude")
    origin_lon: float = Field(..., ge=-180, le=180, description="Departure longitude")
    dest_lat:   float = Field(..., ge=-90, le=90,  description="Arrival latitude")
    dest_lon:   float = Field(..., ge=-180, le=180, description="Arrival longitude")
    waypoints:  int   = Field(default=10, ge=2, le=30,
                              description="Number of route waypoints to score")


@router.post("/route-risk")
async def predict_route_risk(
    req: RouteRiskRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """
    Score the geopolitical and weather risk of a maritime route.

    Interpolates `waypoints` points along the great-circle route between
    origin and dest, then queries the last 7 days of geopolitical events
    and 6 hours of weather data near each waypoint.

    Returns a risk score (0–1), risk level, contributing factors, and a
    plain-language recommendation.
    """
    origin = Point(lat=req.origin_lat, lon=req.origin_lon)
    dest   = Point(lat=req.dest_lat,   lon=req.dest_lon)
    route  = interpolate_waypoints(origin, dest, n=req.waypoints)

    model  = RouteRiskModel(db)
    result = await model.score(origin, dest, route)

    # ── MLflow tracking ───────────────────────────────────────────────────────
    # Log each prediction as a run so we can review historical predictions,
    # detect drift, and eventually train a supervised model on outcomes.
    try:
        mlflow.set_experiment(MLFLOW_EXPERIMENT)
        with mlflow.start_run():
            mlflow.log_params({
                "origin_lat":  req.origin_lat,
                "origin_lon":  req.origin_lon,
                "dest_lat":    req.dest_lat,
                "dest_lon":    req.dest_lon,
                "waypoints":   req.waypoints,
            })
            mlflow.log_metrics({
                "risk_score":    result.risk_score,
                "confidence":    result.confidence,
                "events_found":  result.events_found,
                "route_length_km": result.route_length_km,
            })
            mlflow.set_tag("risk_level", result.risk_level)
    except Exception as exc:
        # Never let MLflow failures break the prediction response
        logger.warning("mlflow.log_failed", error=str(exc))

    logger.info(
        "risk.scored",
        risk_score=result.risk_score,
        risk_level=result.risk_level,
        events_found=result.events_found,
        route_km=result.route_length_km,
    )
    return result.to_dict()
