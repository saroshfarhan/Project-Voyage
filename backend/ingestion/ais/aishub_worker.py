"""
AIS vessel tracking ingestion — AISHub free tier.

AISHub API: https://www.aishub.net/api
Free tier provides JSON/XML vessel positions with rate limiting.
We poll every 60s (respect their fair-use limit).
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

AISHUB_URL = "https://data.aishub.net/ws.php"


class AISHubWorker(BaseIngestionWorker):
    source_name = "aishub"
    poll_interval_seconds = 60.0  # AISHub fair-use: 1 req/min

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=4, max=10))
    async def fetch(self) -> list[dict[str, Any]]:
        if not settings.aishub_api_key:
            logger.warning("aishub.no_api_key", msg="Using mock data — set AISHUB_API_KEY in .env")
            return self._mock_vessels()

        params = {
            "username": settings.aishub_api_key,
            "format": "1",       # JSON
            "output": "json",
            "compress": "0",
            "latmin": -90, "latmax": 90,
            "lonmin": -180, "lonmax": 180,
        }
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(AISHUB_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
            # AISHub returns [metadata, [vessel_list]]
            vessels = data[1] if len(data) > 1 else []
            return [self._normalize(v) for v in vessels]

    async def publish(self, records: list[dict[str, Any]]) -> None:
        from aiokafka import AIOKafkaProducer
        producer = AIOKafkaProducer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            value_serializer=lambda v: json.dumps(v).encode(),
        )
        await producer.start()
        try:
            for record in records:
                await producer.send(settings.kafka_topic_vessel_positions, record)
        finally:
            await producer.stop()

    def _normalize(self, raw: dict[str, Any]) -> dict[str, Any]:
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "mmsi": str(raw.get("MMSI", "")),
            "vessel_name": raw.get("NAME"),
            "vessel_type": raw.get("TYPE"),
            "latitude": float(raw.get("LATITUDE", 0)),
            "longitude": float(raw.get("LONGITUDE", 0)),
            "speed": raw.get("SPEED"),
            "heading": raw.get("HEADING"),
            "course": raw.get("COG"),
            "status": raw.get("NAVSTAT"),
            "destination": raw.get("DESTINATION"),
            "draught": raw.get("DRAUGHT"),
            "source": "aishub",
        }

    def _mock_vessels(self) -> list[dict[str, Any]]:
        """Return a handful of realistic mock vessels for dev/testing."""
        now = datetime.now(timezone.utc).isoformat()
        return [
            {"timestamp": now, "mmsi": "123456789", "vessel_name": "MV HORIZON",
             "vessel_type": "Cargo", "latitude": 1.26, "longitude": 103.82,
             "speed": 12.5, "heading": 45.0, "course": 45.0,
             "status": "underway", "destination": "SGSIN", "source": "mock"},
            {"timestamp": now, "mmsi": "987654321", "vessel_name": "SS ATLANTIC",
             "vessel_type": "Tanker", "latitude": 25.10, "longitude": 55.14,
             "speed": 8.0, "heading": 270.0, "course": 270.0,
             "status": "underway", "destination": "AEDXB", "source": "mock"},
            {"timestamp": now, "mmsi": "456789123", "vessel_name": "MV PACIFIC STAR",
             "vessel_type": "Container", "latitude": 31.23, "longitude": 121.47,
             "speed": 15.2, "heading": 90.0, "course": 90.0,
             "status": "underway", "destination": "CNSHA", "source": "mock"},
        ]
