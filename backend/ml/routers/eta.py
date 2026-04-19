"""
ETA estimation endpoint.

POST /predict/eta
  Body: { origin, dest, vessel_type, speed_knots, risk_score }
  Returns: distance_km, estimated_hours, uncertainty band
"""
from __future__ import annotations

from typing import Any

import mlflow
import structlog
from fastapi import APIRouter
from pydantic import BaseModel, Field

from ml.features.geo import Point
from ml.models.eta_model import estimate_eta

logger = structlog.get_logger()
router = APIRouter()

MLFLOW_EXPERIMENT = "eta-v1"


class ETARequest(BaseModel):
    origin_lat:   float       = Field(..., ge=-90,  le=90)
    origin_lon:   float       = Field(..., ge=-180, le=180)
    dest_lat:     float       = Field(..., ge=-90,  le=90)
    dest_lon:     float       = Field(..., ge=-180, le=180)
    vessel_type:  str | None  = Field(default=None,
                                      description="container, tanker, bulk, cargo, …")
    speed_knots:  float | None = Field(default=None, ge=1, le=40,
                                       description="Override vessel speed in knots")
    risk_score:   float | None = Field(default=None, ge=0, le=1,
                                       description="Route risk score (0–1) for weather penalty")


@router.post("/eta")
async def predict_eta(req: ETARequest) -> dict[str, Any]:
    """
    Estimate the voyage time between two coordinates.

    Uses great-circle distance (haversine) divided by vessel speed. When a
    risk_score is provided, adds a weather penalty to the central estimate.

    Returns the central estimate and an uncertainty band (±15–25%).
    """
    origin = Point(lat=req.origin_lat, lon=req.origin_lon)
    dest   = Point(lat=req.dest_lat,   lon=req.dest_lon)

    result = estimate_eta(
        origin=origin,
        dest=dest,
        vessel_type=req.vessel_type,
        speed_knots=req.speed_knots,
        risk_score=req.risk_score,
    )

    # ── MLflow tracking ───────────────────────────────────────────────────────
    try:
        mlflow.set_experiment(MLFLOW_EXPERIMENT)
        with mlflow.start_run():
            mlflow.log_params({
                "vessel_type": req.vessel_type or "unknown",
                "speed_knots": req.speed_knots or result.speed_knots,
                "risk_score":  req.risk_score,
            })
            mlflow.log_metrics({
                "distance_km":      result.distance_km,
                "estimated_hours":  result.estimated_hours,
                "weather_penalty":  result.weather_penalty_pct,
            })
    except Exception as exc:
        logger.warning("mlflow.log_failed", error=str(exc))

    logger.info(
        "eta.estimated",
        distance_km=result.distance_km,
        estimated_hours=result.estimated_hours,
        vessel_type=req.vessel_type,
    )
    return result.to_dict()
