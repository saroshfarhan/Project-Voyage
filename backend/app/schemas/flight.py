"""Pydantic v2 schemas for flight tracking data."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class FlightPositionIn(BaseModel):
    """Schema for a raw flight position message arriving from Redpanda."""

    timestamp: datetime
    icao24: str = Field(..., min_length=1, max_length=10)
    callsign: str | None = None
    origin_country: str | None = None
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    altitude: float | None = None  # barometric altitude in metres
    on_ground: bool = False
    velocity: float | None = None  # m/s
    heading: float | None = None
    vertical_rate: float | None = None
    source: str = "opensky"


class FlightPositionOut(BaseModel):
    """Schema returned by the REST API — one row per aircraft (latest position)."""

    icao24: str
    callsign: str | None
    origin_country: str | None
    latitude: float | None
    longitude: float | None
    altitude: float | None
    on_ground: bool
    velocity: float | None
    heading: float | None
    vertical_rate: float | None
    source: str
    timestamp: datetime

    model_config = {"from_attributes": True}


class FlightListResponse(BaseModel):
    flights: list[FlightPositionOut]
    count: int
    as_of: datetime

    model_config = {"json_schema_extra": {"example": {"flights": [], "count": 0, "as_of": "2026-01-01T00:00:00Z"}}}


def flight_row_to_dict(row: Any) -> dict[str, Any]:
    """Convert a SQLAlchemy Row (from text query) to a plain dict."""
    return dict(row._mapping)
