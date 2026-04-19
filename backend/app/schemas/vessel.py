"""Pydantic v2 schemas for vessel tracking data."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class VesselPositionIn(BaseModel):
    """Schema for a raw vessel position message arriving from Redpanda."""

    timestamp: datetime
    mmsi: str = Field(..., min_length=1, max_length=15)
    vessel_name: str | None = None
    vessel_type: str | None = None
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    speed: float | None = None
    heading: float | None = None
    course: float | None = None
    status: str | None = None
    destination: str | None = None
    draught: float | None = None
    source: str = "aishub"


class VesselPositionOut(BaseModel):
    """Schema returned by the REST API — one row per vessel (latest position)."""

    mmsi: str
    vessel_name: str | None
    vessel_type: str | None
    latitude: float
    longitude: float
    speed: float | None
    heading: float | None
    course: float | None
    status: str | None
    destination: str | None
    source: str
    timestamp: datetime

    model_config = {"from_attributes": True}


class VesselTrackPoint(BaseModel):
    """A single point in a vessel's historical track."""

    timestamp: datetime
    latitude: float
    longitude: float
    speed: float | None
    heading: float | None

    model_config = {"from_attributes": True}


class VesselDetailOut(BaseModel):
    """Full vessel detail: latest position + recent track history."""

    mmsi: str
    vessel_name: str | None
    vessel_type: str | None
    latest: VesselPositionOut
    track: list[VesselTrackPoint]


class VesselListResponse(BaseModel):
    vessels: list[VesselPositionOut]
    count: int
    as_of: datetime

    model_config = {"json_schema_extra": {"example": {"vessels": [], "count": 0, "as_of": "2026-01-01T00:00:00Z"}}}


def vessel_row_to_dict(row: Any) -> dict[str, Any]:
    """Convert a SQLAlchemy Row (from text query) to a plain dict."""
    return dict(row._mapping)
