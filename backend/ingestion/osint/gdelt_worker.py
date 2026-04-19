"""
OSINT ingestion — GDELT Project (free, no API key).

GDELT updates every 15 minutes with global news/event data.
We fetch the latest 15-min event file and filter for logistics-relevant events.
https://www.gdeltproject.org/data.html
"""
import csv
import io
import json
import zipfile
from datetime import datetime, timezone
from typing import Any

import httpx
import structlog
from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.config import get_settings
from ingestion.base import BaseIngestionWorker

logger = structlog.get_logger()
settings = get_settings()

GDELT_LASTUPDATE = "http://data.gdeltproject.org/gdeltv2/lastupdate.txt"

# CAMEO event codes relevant to logistics/shipping disruption
RELEVANT_CAMEO_CODES = {
    "14",  # Protest / demonstrate
    "17",  # Coerce
    "18",  # Assault
    "19",  # Fight
    "20",  # Use unconventional mass violence
    "0211", # Appeal for military protection
}


class GDELTWorker(BaseIngestionWorker):
    source_name = "gdelt"
    poll_interval_seconds = 900.0  # 15 minutes — GDELT update cadence

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=10, max=60))
    async def fetch(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=60) as client:
            # Get URL of latest 15-min update file
            resp = await client.get(GDELT_LASTUPDATE)
            resp.raise_for_status()

            # lastupdate.txt has 3 lines; second line is the events CSV zip
            lines = resp.text.strip().split("\n")
            if len(lines) < 2:
                return []
            zip_url = lines[1].split(" ")[-1].strip()

            # Download and parse the CSV
            zip_resp = await client.get(zip_url)
            zip_resp.raise_for_status()

            with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
                csv_name = zf.namelist()[0]
                with zf.open(csv_name) as f:
                    reader = csv.reader(io.TextIOWrapper(f, encoding="utf-8"), delimiter="\t")
                    events = []
                    for row in reader:
                        if len(row) < 60:
                            continue
                        # Filter: must have lat/lon and be a relevant event type
                        event_code = row[26] if len(row) > 26 else ""
                        lat = row[53] if len(row) > 53 else ""
                        lon = row[54] if len(row) > 54 else ""
                        if not lat or not lon:
                            continue
                        if not any(event_code.startswith(c) for c in RELEVANT_CAMEO_CODES):
                            continue
                        events.append(self._normalize(row))
                    return events

    async def publish(self, records: list[dict[str, Any]]) -> None:
        from aiokafka import AIOKafkaProducer
        producer = AIOKafkaProducer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            value_serializer=lambda v: json.dumps(v).encode(),
        )
        await producer.start()
        try:
            for record in records:
                await producer.send(settings.kafka_topic_osint_events, record)
        finally:
            await producer.stop()

    def _normalize(self, row: list[str]) -> dict[str, Any]:
        try:
            lat = float(row[53])
            lon = float(row[54])
        except (ValueError, IndexError):
            lat, lon = None, None

        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": "conflict",
            "source": "gdelt",
            "title": f"GDELT Event: {row[26] if len(row) > 26 else 'unknown'}",
            "description": f"Actor1: {row[6] if len(row) > 6 else ''} | Actor2: {row[16] if len(row) > 16 else ''}",
            "latitude": lat,
            "longitude": lon,
            "country": row[51] if len(row) > 51 else None,
            "severity": None,  # Phase 2: ML model scores this
            "url": row[57] if len(row) > 57 else None,
            "source_event_id": row[0] if row else None,
        }
