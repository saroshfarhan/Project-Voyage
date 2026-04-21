"""
NASA EONET (Earth Observatory Natural Event Tracker) ingestion.
Free, no API key required.

Why EONET matters for cargo routing:
  - Tropical cyclones (category 3+) can close major shipping lanes for days
  - Severe storms in the Bay of Bengal, South China Sea, and Gulf of Mexico
    are direct threats to vessel safety
  - Wildfires near port cities (Australian ports, US West Coast) disrupt ops
  - Volcanic eruptions affect both maritime and air corridors

EONET covers 13 event categories:
  Drought, Dust/Haze, Earthquakes (we defer to USGS for these),
  Floods, Landslides, Manmade, Sea/Lake Ice, Severe Storms,
  Snow, Temperature Extremes, Volcanoes, Water Color, Wildfires

Source: https://eonet.gsfc.nasa.gov/api/v2.1/events
Updates: near-real-time, events stay open until closed by analysts

We filter to maritime-relevant categories and severity indicators
from WorldMonitor's open-source intelligence pattern.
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

EONET_URL = "https://eonet.gsfc.nasa.gov/api/v2.1/events"

# Event categories relevant to cargo routing
_RELEVANT_CATEGORIES = {
    "Severe Storms",
    "Tropical Cyclones",
    "Floods",
    "Volcanoes",
    "Wildfires",
    "Dust and Haze",
}

_SEVERITY_MAP = {
    "Severe Storms":     0.65,
    "Tropical Cyclones": 0.85,
    "Floods":            0.55,
    "Volcanoes":         0.70,
    "Wildfires":         0.40,
    "Dust and Haze":     0.25,
}

_EVENT_TYPE_MAP = {
    "Severe Storms":     "severe_storm",
    "Tropical Cyclones": "cyclone",
    "Floods":            "flood",
    "Volcanoes":         "volcano",
    "Wildfires":         "wildfire",
    "Dust and Haze":     "dust_haze",
}

_RADIUS_MAP = {
    "Severe Storms":     200.0,
    "Tropical Cyclones": 400.0,
    "Floods":            100.0,
    "Volcanoes":          50.0,
    "Wildfires":          75.0,
    "Dust and Haze":     300.0,
}


class EONETWorker(BaseIngestionWorker):
    """
    Fetches NASA EONET natural disaster events every 6 hours.

    All events are normalised into the geopolitical_events schema
    with source="eonet" so the route risk scorer picks them up with
    no additional changes. Only open (active) events are fetched.
    """

    source_name = "eonet"
    poll_interval_seconds = 6 * 3600.0

    async def fetch(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                EONET_URL,
                params={
                    "status": "open",      # only active events
                    "days": 30,            # last 30 days
                    "limit": 200,
                },
            )
            resp.raise_for_status()
            data = resp.json()

        events = data.get("events", [])
        now = datetime.now(timezone.utc).isoformat()
        results: list[dict[str, Any]] = []

        for event in events:
            title = event.get("title", "Unknown Event")

            # Determine category
            categories = event.get("categories", [])
            category_names = [
                c.get("title") or c.get("name", "") for c in categories
            ]
            matched_cat = next(
                (c for c in category_names if c in _RELEVANT_CATEGORIES),
                None,
            )
            if not matched_cat:
                continue

            severity  = _SEVERITY_MAP.get(matched_cat, 0.4)
            etype     = _EVENT_TYPE_MAP.get(matched_cat, "disaster")
            radius_km = _RADIUS_MAP.get(matched_cat, 100.0)

            # Get latest geometry point
            geometries = event.get("geometries", [])
            if not geometries:
                continue

            latest_geom = geometries[-1]
            coords = latest_geom.get("coordinates")
            if not coords or len(coords) < 2:
                continue

            # EONET coords are [lon, lat]
            lon, lat = float(coords[0]), float(coords[1])

            event_date = latest_geom.get("date", now)

            url = event.get("sources", [{}])[0].get("url") if event.get("sources") else None

            results.append({
                "timestamp": event_date,
                "event_type": etype,
                "source": "eonet",
                "title": f"{matched_cat}: {title}",
                "description": (
                    f"Category: {matched_cat} | "
                    f"Status: Open | "
                    f"Source: NASA EONET"
                ),
                "latitude": lat,
                "longitude": lon,
                "country": None,
                "severity": round(severity, 3),
                "radius_km": radius_km,
                "url": url,
                "expires_at": None,
            })

        logger.info("eonet.fetched", count=len(results))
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
