"""
Flight tracking ingestion — OpenSky Network (free, no API key required).

OpenSky REST API: https://opensky-network.org/api/states/all
Returns all aircraft state vectors globally, updates every ~5-10s.

Rate limits (anonymous):
  - ~400 API credits per day; states/all costs 1 credit per request.
  - We poll once per hour (24 calls/day) — well within budget.
  - On 429 or any transient error: log once and return [].
    The next scheduled hourly run will try again — no retries within
    the same run, no tenacity noise in the logs.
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

OPENSKY_URL = "https://opensky-network.org/api/states/all"

# OpenSky state vector field order
FIELDS = [
    "icao24", "callsign", "origin_country", "time_position",
    "last_contact", "longitude", "latitude", "baro_altitude",
    "on_ground", "velocity", "true_track", "vertical_rate",
    "sensors", "geo_altitude", "squawk", "spi", "position_source",
]


class OpenSkyWorker(BaseIngestionWorker):
    source_name = "opensky"
    poll_interval_seconds = 3600.0  # 1 hour — matches the ARQ cron schedule

    async def fetch(self) -> list[dict[str, Any]]:
        """
        Fetch current aircraft state vectors from OpenSky.

        Returns an empty list (without raising) on any failure — rate limit,
        network error, or server error. The next hourly cron run will retry.
        Never retries within the same run: that wastes credits and produces
        noisy tracebacks for what is a perfectly normal daily budget exhaustion.
        """
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(OPENSKY_URL)
        except httpx.RequestError as exc:
            logger.warning("opensky.request_error", error=str(exc))
            return []

        if resp.status_code == 429:
            logger.warning(
                "opensky.rate_limited",
                msg="Daily API credit budget exhausted; next attempt in ~1 hour",
                retry_after=resp.headers.get("Retry-After"),
            )
            return []

        if not resp.is_success:
            logger.warning("opensky.http_error", status=resp.status_code)
            return []

        data = resp.json()
        states = data.get("states", []) or []
        return [self._normalize(s) for s in states if s[5] and s[6]]  # must have lat/lon

    async def publish(self, records: list[dict[str, Any]]) -> None:
        from aiokafka import AIOKafkaProducer
        producer = AIOKafkaProducer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            value_serializer=lambda v: json.dumps(v).encode(),
        )
        await producer.start()
        try:
            for record in records:
                await producer.send(settings.kafka_topic_flight_positions, record)
        finally:
            await producer.stop()

    def _normalize(self, state: list[Any]) -> dict[str, Any]:
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "icao24": state[0],
            "callsign": (state[1] or "").strip() or None,
            "origin_country": state[2],
            "longitude": state[5],
            "latitude": state[6],
            "altitude": state[7],      # baro altitude in meters
            "on_ground": bool(state[8]),
            "velocity": state[9],       # m/s
            "heading": state[10],       # true track in degrees
            "vertical_rate": state[11],
            "source": "opensky",
        }
