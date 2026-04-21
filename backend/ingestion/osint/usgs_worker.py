"""
USGS Earthquake ingestion — free, no API key required.

Why earthquakes matter for cargo routing:
  - Magnitude 6+ earthquakes near ports can close them for days
  - Seismic events near the Suez Canal, Panama Canal, or Malacca Strait
    are direct route disruption signals
  - Tsunami risk from Pacific/Indian Ocean earthquakes affects coastal routes
  - Aftershock sequences in conflict zones compound humanitarian crises
    (directly amplifying HAPI food insecurity / displacement signals)

Source: USGS Earthquake Hazards Program
  https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php

We pull the "significant" feed (mag 4.5+) for the past 7 days.
USGS updates this every 5 minutes — we poll every 6 hours which is
more than sufficient for route planning purposes.
"""
import json
from datetime import datetime, timezone
from typing import Any

import httpx
import structlog

from app.core.config import get_settings
from ingestion.base import BaseIngestionWorker

logger = structlog.get_logger()
settings = get_settings()

# Significant quakes (M4.5+) past 7 days — reasonable for route risk
USGS_FEED = (
    "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/"
    "4.5_week.geojson"
)

# Severity mapping: magnitude → 0-1 scale
# M4.5 = 0.20, M5.5 = 0.45, M6.5 = 0.65, M7+ = 0.85+
def _mag_to_severity(mag: float) -> float:
    if mag >= 8.0:  return 1.00
    if mag >= 7.0:  return 0.90
    if mag >= 6.5:  return 0.75
    if mag >= 6.0:  return 0.60
    if mag >= 5.5:  return 0.45
    if mag >= 5.0:  return 0.35
    if mag >= 4.5:  return 0.20
    return 0.10


class USGSWorker(BaseIngestionWorker):
    """
    Fetches USGS earthquake data every 6 hours.

    Earthquakes are normalised into the geopolitical_events schema with
    event_type="earthquake" so the route planner's risk scorer picks them
    up automatically — no schema changes required.
    """

    source_name = "usgs"
    poll_interval_seconds = 6 * 3600.0

    async def fetch(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(USGS_FEED)
            resp.raise_for_status()
            data = resp.json()

        features = data.get("features", [])
        now = datetime.now(timezone.utc).isoformat()
        results: list[dict[str, Any]] = []

        for feat in features:
            props = feat.get("properties", {})
            geom  = feat.get("geometry", {})
            coords = geom.get("coordinates", [])

            if len(coords) < 2:
                continue

            lon, lat = float(coords[0]), float(coords[1])
            depth_km = float(coords[2]) if len(coords) > 2 else None
            mag = props.get("mag")
            if mag is None:
                continue
            mag = float(mag)

            # Epoch ms → ISO string
            time_ms = props.get("time") or props.get("updated")
            if time_ms:
                event_time = datetime.fromtimestamp(
                    int(time_ms) / 1000, tz=timezone.utc
                ).isoformat()
            else:
                event_time = now

            place = props.get("place", "Unknown location")
            severity = _mag_to_severity(mag)
            url = props.get("url") or props.get("detail")

            # Affected radius scales roughly with magnitude
            radius_km = 10 * (10 ** (0.4 * (mag - 4.0)))  # empirical approximation

            results.append({
                "timestamp": event_time,
                "event_type": "earthquake",
                "source": "usgs",
                "title": f"M{mag:.1f} Earthquake — {place}",
                "description": (
                    f"Magnitude: {mag:.1f} | "
                    f"Depth: {depth_km:.0f} km | "
                    f"Location: {place}"
                ),
                "latitude": lat,
                "longitude": lon,
                "country": None,   # USGS doesn't provide country
                "severity": round(severity, 3),
                "radius_km": round(min(radius_km, 500), 1),
                "url": url,
                "expires_at": None,
            })

        logger.info("usgs.fetched", count=len(results))
        return results

    async def publish(self, records: list[dict[str, Any]]) -> None:
        from aiokafka import AIOKafkaProducer
        producer = AIOKafkaProducer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            value_serializer=lambda v: json.dumps(v, default=str).encode(),
        )
        await producer.start()
        try:
            for record in records:
                await producer.send(settings.kafka_topic_osint_events, record)
        finally:
            await producer.stop()
