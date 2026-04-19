"""
Flight data access — queries against the flight_latest upsert table.

Architecture note:
  We no longer use a TimescaleDB hypertable for flights. The old
  flight_tracks hypertable appended every OpenSky snapshot and grew at
  ~3 GB/day on a laptop. flight_latest stores one row per icao24,
  updated in-place — permanently ~2 MB regardless of uptime.

  No DISTINCT ON needed: each icao24 already has exactly one row.
  INSERT ... ON CONFLICT (icao24) DO UPDATE handles deduplication at
  write time, so reads are a plain SELECT.
"""
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.flight import FlightPositionOut, flight_row_to_dict


async def get_latest_positions(
    db: AsyncSession,
    limit: int = 500,
    airborne_only: bool = False,
) -> list[FlightPositionOut]:
    """
    Return the current state vector for every tracked aircraft.

    airborne_only=True excludes ground vehicles and parked aircraft —
    recommended for the live map view.
    """
    where = "WHERE on_ground = FALSE" if airborne_only else ""
    result = await db.execute(
        text(f"""
            SELECT
                id, timestamp, icao24, callsign, origin_country,
                latitude, longitude, altitude, on_ground,
                velocity, heading, vertical_rate, source
            FROM flight_latest
            {where}
            ORDER BY timestamp DESC
            LIMIT :limit
        """),
        {"limit": limit},
    )
    rows = result.fetchall()
    return [FlightPositionOut(**flight_row_to_dict(row)) for row in rows]


async def get_flight_latest(
    db: AsyncSession,
    icao24: str,
) -> FlightPositionOut | None:
    """Return the current known state for a single aircraft, or None."""
    result = await db.execute(
        text("""
            SELECT
                id, timestamp, icao24, callsign, origin_country,
                latitude, longitude, altitude, on_ground,
                velocity, heading, vertical_rate, source
            FROM flight_latest
            WHERE icao24 = :icao24
        """),
        {"icao24": icao24},
    )
    row = result.fetchone()
    if row is None:
        return None
    return FlightPositionOut(**flight_row_to_dict(row))


async def bulk_upsert_flight_positions(
    db: AsyncSession,
    positions: list[dict[str, Any]],
) -> int:
    """
    Upsert a batch of flight positions into flight_latest.

    Each icao24 gets exactly one row. Within the batch we first deduplicate
    by icao24 (keeping the latest timestamp), then upsert. The ON CONFLICT
    clause skips an update if the incoming timestamp is not newer than what's
    already stored — handles out-of-order Kafka messages gracefully.

    Returns the number of distinct aircraft upserted.
    """
    if not positions:
        return 0

    # Deduplicate within the batch: keep the newest position per icao24.
    # OpenSky can send the same aircraft twice in one snapshot.
    latest_by_icao24: dict[str, dict] = {}
    for p in positions:
        icao24 = p.get("icao24", "")
        if not icao24:
            continue
        existing = latest_by_icao24.get(icao24)
        if existing is None:
            latest_by_icao24[icao24] = p
        else:
            # Keep whichever has the newer timestamp
            p_ts = p.get("timestamp") or datetime.min.replace(tzinfo=timezone.utc)
            e_ts = existing.get("timestamp") or datetime.min.replace(tzinfo=timezone.utc)
            if p_ts > e_ts:
                latest_by_icao24[icao24] = p

    rows = [
        {
            "timestamp": p.get("timestamp") or datetime.now(timezone.utc),
            "icao24": p["icao24"],
            "callsign": p.get("callsign"),
            "origin_country": p.get("origin_country"),
            "latitude": p.get("latitude"),
            "longitude": p.get("longitude"),
            "altitude": p.get("altitude"),
            "on_ground": bool(p.get("on_ground", False)),
            "velocity": p.get("velocity"),
            "heading": p.get("heading"),
            "vertical_rate": p.get("vertical_rate"),
            "source": p.get("source", "opensky"),
        }
        for p in latest_by_icao24.values()
    ]

    await db.execute(
        text("""
            INSERT INTO flight_latest (
                timestamp, icao24, callsign, origin_country,
                latitude, longitude, altitude, on_ground,
                velocity, heading, vertical_rate, source
            ) VALUES (
                :timestamp, :icao24, :callsign, :origin_country,
                :latitude, :longitude, :altitude, :on_ground,
                :velocity, :heading, :vertical_rate, :source
            )
            ON CONFLICT (icao24) DO UPDATE SET
                timestamp      = EXCLUDED.timestamp,
                callsign       = COALESCE(EXCLUDED.callsign,       flight_latest.callsign),
                origin_country = COALESCE(EXCLUDED.origin_country, flight_latest.origin_country),
                latitude       = EXCLUDED.latitude,
                longitude      = EXCLUDED.longitude,
                altitude       = EXCLUDED.altitude,
                on_ground      = EXCLUDED.on_ground,
                velocity       = EXCLUDED.velocity,
                heading        = EXCLUDED.heading,
                vertical_rate  = EXCLUDED.vertical_rate,
                source         = EXCLUDED.source
            WHERE flight_latest.timestamp < EXCLUDED.timestamp
        """),
        rows,
    )
    await db.commit()
    return len(rows)


# Keep old name as alias so existing imports don't break during transition
bulk_insert_flight_positions = bulk_upsert_flight_positions
