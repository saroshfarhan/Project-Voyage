"""Vessel tracking REST endpoints."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import verify_api_key
from app.schemas.vessel import VesselDetailOut, VesselListResponse
from app.services import vessel_service

router = APIRouter()


@router.get(
    "/",
    response_model=VesselListResponse,
    dependencies=[Depends(verify_api_key)],
    summary="Latest position for every tracked vessel",
)
async def list_vessels(
    limit: int = Query(default=500, le=2000, description="Max vessels to return"),
    db: AsyncSession = Depends(get_db),
) -> VesselListResponse:
    """
    Returns the single most-recent position per MMSI.

    Backed by a DISTINCT ON (mmsi) query against the TimescaleDB hypertable —
    typically sub-10ms for thousands of vessels.
    """
    vessels = await vessel_service.get_latest_positions(db, limit=limit)
    return VesselListResponse(
        vessels=vessels,
        count=len(vessels),
        as_of=datetime.now(timezone.utc),
    )


@router.get(
    "/{mmsi}",
    response_model=VesselDetailOut,
    dependencies=[Depends(verify_api_key)],
    summary="Full detail + track history for a single vessel",
)
async def get_vessel(
    mmsi: str,
    track_hours: int = Query(default=24, ge=1, le=168, description="Hours of track history"),
    db: AsyncSession = Depends(get_db),
) -> VesselDetailOut:
    """
    Returns the latest position plus a time-ordered track for the given MMSI.

    track_hours controls how far back to look (default 24h, max 7 days).
    TimescaleDB chunk pruning makes this fast even over long windows.
    """
    latest = await vessel_service.get_vessel_latest(db, mmsi)
    if latest is None:
        raise HTTPException(status_code=404, detail=f"Vessel {mmsi} not found")

    track = await vessel_service.get_vessel_track(db, mmsi, hours=track_hours)
    return VesselDetailOut(
        mmsi=mmsi,
        vessel_name=latest.vessel_name,
        vessel_type=latest.vessel_type,
        latest=latest,
        track=track,
    )
