"""
Weather data ingestion — Open-Meteo (completely free, no API key).

https://open-meteo.com/en/docs
Fetches hourly forecasts for a configurable grid of lat/lon points.
Critical shipping lanes are pre-defined as the default grid.
"""
import json
from datetime import datetime, timezone
from typing import Any

import httpx
import structlog
from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.config import get_settings
from ingestion.base import BaseIngestionWorker

logger = structlog.get_logger()
settings = get_settings()

OPENMETEO_URL = "https://api.open-meteo.com/v1/forecast"

# Key shipping lanes: Singapore Strait, Suez Canal, Red Sea, English Channel,
# Strait of Hormuz, South China Sea, Panama Canal approaches
SHIPPING_LANE_POINTS = [
    (1.26, 103.82, "Singapore Strait"),
    (30.00, 32.55, "Suez Canal"),
    (15.00, 42.00, "Red Sea"),
    (51.00, 2.00, "English Channel"),
    (26.50, 56.25, "Strait of Hormuz"),
    (10.00, 115.00, "South China Sea"),
    (9.00, -79.50, "Panama Canal"),
    (36.00, -5.35, "Strait of Gibraltar"),
    (-34.00, 18.50, "Cape of Good Hope"),
    (54.00, 19.00, "Baltic Sea"),
]


class OpenMeteoWorker(BaseIngestionWorker):
    source_name = "open-meteo"
    poll_interval_seconds = 3600.0  # Hourly — forecasts don't change faster

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=4, max=30))
    async def fetch(self) -> list[dict[str, Any]]:
        records = []
        async with httpx.AsyncClient(timeout=30) as client:
            for lat, lon, name in SHIPPING_LANE_POINTS:
                params = {
                    "latitude": lat,
                    "longitude": lon,
                    "current": [
                        "wind_speed_10m",
                        "wind_direction_10m",
                        "precipitation",
                        "weather_code",
                        "visibility",
                    ],
                    "wind_speed_unit": "kmh",
                    "timezone": "UTC",
                }
                resp = await client.get(OPENMETEO_URL, params=params)
                resp.raise_for_status()
                data = resp.json()
                records.append(self._normalize(data, lat, lon, name))
        return records

    async def publish(self, records: list[dict[str, Any]]) -> None:
        from aiokafka import AIOKafkaProducer
        producer = AIOKafkaProducer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            value_serializer=lambda v: json.dumps(v).encode(),
        )
        await producer.start()
        try:
            for record in records:
                await producer.send(settings.kafka_topic_weather_events, record)
        finally:
            await producer.stop()

    def _normalize(self, data: dict[str, Any], lat: float, lon: float, location: str) -> dict[str, Any]:
        current = data.get("current", {})
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "latitude": lat,
            "longitude": lon,
            "location_name": location,
            "wind_speed_kmh": current.get("wind_speed_10m"),
            "wind_direction": current.get("wind_direction_10m"),
            "precipitation_mm": current.get("precipitation"),
            "weather_code": current.get("weather_code"),
            "visibility_km": current.get("visibility"),
            "is_forecast": False,
            "source": "open-meteo",
        }
