"""Flight tracking REST endpoints."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import verify_api_key
from app.schemas.flight import FlightListResponse, FlightPositionOut
from app.services import flight_service

router = APIRouter()


@router.get(
    "/",
    response_model=FlightListResponse,
    dependencies=[Depends(verify_api_key)],
    summary="Latest state vector for every tracked aircraft",
)
async def list_flights(
    limit: int = Query(default=500, le=2000, description="Max aircraft to return"),
    airborne_only: bool = Query(default=False, description="Exclude aircraft on the ground"),
    db: AsyncSession = Depends(get_db),
) -> FlightListResponse:
    """
    Returns the single most-recent state vector per ICAO24 address.

    Use airborne_only=true on the map view to skip parked aircraft.
    """
    flights = await flight_service.get_latest_positions(
        db, limit=limit, airborne_only=airborne_only
    )
    return FlightListResponse(
        flights=flights,
        count=len(flights),
        as_of=datetime.now(timezone.utc),
    )


@router.get(
    "/{icao24}",
    response_model=FlightPositionOut,
    dependencies=[Depends(verify_api_key)],
    summary="Latest state vector for a single aircraft",
)
async def get_flight(
    icao24: str,
    db: AsyncSession = Depends(get_db),
) -> FlightPositionOut:
    """Returns the most recent known position for the given ICAO24 hex address."""
    flight = await flight_service.get_flight_latest(db, icao24.lower())
    if flight is None:
        raise HTTPException(status_code=404, detail=f"Aircraft {icao24} not found")
    return flight
