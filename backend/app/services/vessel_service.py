"""
Vessel data access — all TimescaleDB queries for vessel tracking.

Key query pattern — DISTINCT ON:
  TimescaleDB/PostgreSQL's DISTINCT ON (col) returns one row per unique
  value of col, using the ORDER BY to decide which row wins. Combined with
  our (mmsi, timestamp DESC) index, this is a highly efficient "latest
  position per vessel" query — no subquery or window function needed.

  SELECT DISTINCT ON (mmsi) ...
  FROM vessel_tracks
  ORDER BY mmsi, timestamp DESC
"""
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.vessel import VesselPositionOut, VesselTrackPoint, vessel_row_to_dict


async def get_latest_positions(
    db: AsyncSession,
    limit: int = 500,
) -> list[VesselPositionOut]:
    """
    Return the most recent position for every tracked vessel, newest first.

    The DISTINCT ON pattern reads from the tip of each mmsi's chunk —
    typically sub-10ms for tens of thousands of vessels.
    """
    result = await db.execute(
        text("""
            SELECT DISTINCT ON (mmsi)
                id,
                timestamp,
                mmsi,
                vessel_name,
                vessel_type,
                latitude,
                longitude,
                speed,
                heading,
                course,
                status,
                destination,
                source
            FROM vessel_tracks
            ORDER BY mmsi, timestamp DESC
            LIMIT :limit
        """),
        {"limit": limit},
    )
    rows = result.fetchall()
    return [VesselPositionOut(**vessel_row_to_dict(row)) for row in rows]


async def get_vessel_latest(
    db: AsyncSession,
    mmsi: str,
) -> VesselPositionOut | None:
    """Return the single most recent position for a vessel, or None."""
    result = await db.execute(
        text("""
            SELECT
                id, timestamp, mmsi, vessel_name, vessel_type,
                latitude, longitude, speed, heading, course,
                status, destination, source
            FROM vessel_tracks
            WHERE mmsi = :mmsi
            ORDER BY timestamp DESC
            LIMIT 1
        """),
        {"mmsi": mmsi},
    )
    row = result.fetchone()
    if row is None:
        return None
    return VesselPositionOut(**vessel_row_to_dict(row))


async def get_vessel_track(
    db: AsyncSession,
    mmsi: str,
    hours: int = 24,
    limit: int = 1000,
) -> list[VesselTrackPoint]:
    """
    Return the position history for a vessel over the last N hours.

    TimescaleDB excels here: the (mmsi, timestamp) index + time-based
    chunk pruning means it only scans the relevant day chunks.
    """
    result = await db.execute(
        text("""
            SELECT timestamp, latitude, longitude, speed, heading
            FROM vessel_tracks
            WHERE mmsi = :mmsi
              AND timestamp >= NOW() - INTERVAL '1 hour' * :hours
            ORDER BY timestamp DESC
            LIMIT :limit
        """),
        {"mmsi": mmsi, "hours": hours, "limit": limit},
    )
    rows = result.fetchall()
    return [VesselTrackPoint(**vessel_row_to_dict(row)) for row in rows]


async def insert_vessel_position(
    db: AsyncSession,
    position: dict[str, Any],
) -> None:
    """
    Insert a single normalised vessel position into vessel_tracks.

    Called by the Kafka consumer (db_writer) for each message it processes.
    We use a raw INSERT — no ORM overhead for high-throughput writes.
    """
    await db.execute(
        text("""
            INSERT INTO vessel_tracks (
                timestamp, mmsi, vessel_name, vessel_type,
                latitude, longitude, speed, heading, course,
                status, destination, draught, source
            ) VALUES (
                :timestamp, :mmsi, :vessel_name, :vessel_type,
                :latitude, :longitude, :speed, :heading, :course,
                :status, :destination, :draught, :source
            )
        """),
        {
            "timestamp": position.get("timestamp") or datetime.now(timezone.utc),
            "mmsi": position["mmsi"],
            "vessel_name": position.get("vessel_name"),
            "vessel_type": position.get("vessel_type"),
            "latitude": position["latitude"],
            "longitude": position["longitude"],
            "speed": position.get("speed"),
            "heading": position.get("heading"),
            "course": position.get("course"),
            "status": position.get("status"),
            "destination": position.get("destination"),
            "draught": position.get("draught"),
            "source": position.get("source", "aishub"),
        },
    )
    await db.commit()


async def bulk_insert_vessel_positions(
    db: AsyncSession,
    positions: list[dict[str, Any]],
) -> int:
    """
    Insert a batch of vessel positions in a single transaction.

    The consumer accumulates messages and flushes every N records or T seconds.
    Batching dramatically reduces per-row transaction overhead — TimescaleDB
    can ingest hundreds of rows per commit rather than one per commit.

    Returns the number of rows inserted.
    """
    if not positions:
        return 0

    rows = [
        {
            "timestamp": p.get("timestamp") or datetime.now(timezone.utc),
            "mmsi": p["mmsi"],
            "vessel_name": p.get("vessel_name"),
            "vessel_type": p.get("vessel_type"),
            "latitude": p["latitude"],
            "longitude": p["longitude"],
            "speed": p.get("speed"),
            "heading": p.get("heading"),
            "course": p.get("course"),
            "status": p.get("status"),
            "destination": p.get("destination"),
            "draught": p.get("draught"),
            "source": p.get("source", "aishub"),
        }
        for p in positions
    ]

    await db.execute(
        text("""
            INSERT INTO vessel_tracks (
                timestamp, mmsi, vessel_name, vessel_type,
                latitude, longitude, speed, heading, course,
                status, destination, draught, source
            ) VALUES (
                :timestamp, :mmsi, :vessel_name, :vessel_type,
                :latitude, :longitude, :speed, :heading, :course,
                :status, :destination, :draught, :source
            )
        """),
        rows,
    )
    await db.commit()
    return len(rows)
