"""
Pydantic v2 schemas for route planning.
"""
from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class CargoPriority(str, Enum):
    high   = "high"    # pharmaceuticals, medical supplies, perishables
    medium = "medium"  # general cargo, industrial equipment
    low    = "low"     # bulk commodities, non-urgent goods


class RouteMode(str, Enum):
    sea = "sea"
    air = "air"


class RoutePlanRequest(BaseModel):
    origin:              str           = Field(..., description="Origin port, city, or country")
    destination:         str           = Field(..., description="Destination port, city, or country")
    priority:            CargoPriority = CargoPriority.medium
    cargo_weight_tons:   float         = Field(default=10.0, ge=0.01, le=200_000)
    cargo_description:   Optional[str] = Field(None, description="Brief cargo description")


class CarrierQuote(BaseModel):
    name:          str
    price_usd:     int
    transit_days:  float
    notes:         Optional[str] = None


class RouteRiskFactor(BaseModel):
    type:        str    # conflict | weather | earthquake | disaster | displacement
    description: str
    severity:    float  # 0-1


class PlannedRoute(BaseModel):
    id:           str          # "safest" | "fastest" | "cheapest" | "air_express"
    label:        str
    mode:         RouteMode
    colour:       str          # hex — used by deck.gl PathLayer
    waypoints:    list[list[float]]  # [[lon, lat], ...] deck.gl order
    distance_km:  int
    eta_days:     float
    cost_usd:     int
    risk_score:   float        # 0-1
    risk_level:   str          # low | medium | high | critical
    risk_factors: list[RouteRiskFactor]
    carriers:     list[CarrierQuote]
    via:          list[str]    # human-readable: ["Malacca Strait", "Suez Canal", "Mediterranean"]


class RoutePlanResponse(BaseModel):
    origin:             str
    destination:        str
    origin_coords:      list[float]   # [lon, lat]
    destination_coords: list[float]   # [lon, lat]
    routes:             list[PlannedRoute]
    generated_at:       str
    data_sources:       list[str]     # which live sources influenced risk scoring
