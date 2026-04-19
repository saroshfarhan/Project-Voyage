"""
Humanitarian data ingestion — UN OCHA HAPI (Humanitarian API).

Why HAPI instead of ACLED?
  - No API key or registration needed
  - Purpose-built for the Voyage use case: routing life-saving cargo means
    you need to know *where* humanitarian emergencies are, not just gunfire
    coordinates
  - Covers food insecurity, displacement, refugee movements, and funding
    gaps — all direct signals for cargo demand and routing priority
  - Conflict events (sourced internally from ACLED) are available through
    HAPI without requiring ACLED credentials

HAPI docs: https://hapi.humdata.org/docs

Data we pull:
  - /coordination-context/conflict-event  → armed conflict locations
  - /food/food-security                   → food consumption scores (FCS)
  - /population-social/idps               → internally displaced persons

All records are normalised into the geopolitical_events schema and
published to the `osint_events` Kafka topic for the OSINT consumer.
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

HAPI_BASE = "https://hapi.humdata.org"
APP_ID = "project-voyage"       # identifies our app in HAPI logs, no auth needed
PAGE_SIZE = 10_000               # HAPI max page size

# Event severity mapping (0–1 scale for risk scoring in Phase 2)
_SEVERITY = {
    # Conflict event types
    "battles": 0.9,
    "explosions/remote violence": 0.85,
    "violence against civilians": 0.8,
    "riots": 0.5,
    "protests": 0.2,
    # Food security IPC phases (1=minimal → 5=catastrophe)
    "IPC Phase 5: Catastrophe/Famine": 1.0,
    "IPC Phase 4: Emergency": 0.8,
    "IPC Phase 3: Crisis": 0.6,
    "IPC Phase 2: Stressed": 0.3,
}


class HAPIWorker(BaseIngestionWorker):
    """
    Fetches humanitarian situation data from HAPI every 6 hours.

    Humanitarian data changes slowly (food security surveys are weekly or
    monthly; conflict event datasets update daily). Polling every 6 hours
    is more than sufficient and respects HAPI's fair-use guidelines.
    """

    source_name = "hapi"
    poll_interval_seconds = 6 * 3600.0  # 6 hours

    async def fetch(self) -> list[dict[str, Any]]:
        """Fetch from all HAPI endpoints and return normalised records."""
        records: list[dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=60, base_url=HAPI_BASE) as client:
            records.extend(await self._fetch_conflict_events(client))
            records.extend(await self._fetch_food_security(client))
            records.extend(await self._fetch_idps(client))
        logger.info("hapi.fetched", total=len(records))
        return records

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

    # ── Private fetch helpers ─────────────────────────────────────────────────

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=5, max=30))
    async def _fetch_conflict_events(
        self, client: httpx.AsyncClient
    ) -> list[dict[str, Any]]:
        """Armed conflict events — locations, types, fatalities."""
        resp = await client.get(
            "/api/v1/coordination-context/conflict-event",
            params={
                "app_identifier": APP_ID,
                "output_format": "json",
                "limit": PAGE_SIZE,
            },
        )
        resp.raise_for_status()
        data = resp.json().get("data", [])

        now = datetime.now(timezone.utc).isoformat()
        results = []
        for item in data:
            lat = item.get("latitude")
            lon = item.get("longitude")
            if lat is None or lon is None:
                continue

            event_type = (item.get("event_type") or "conflict").lower()
            severity = _SEVERITY.get(event_type, 0.5)

            results.append({
                "timestamp": now,
                "event_type": "conflict",
                "source": "hapi",
                "title": f"{item.get('event_type', 'Conflict')} — {item.get('location_name', '')}",
                "description": (
                    f"Events: {item.get('events', 0)} | "
                    f"Fatalities: {item.get('fatalities', 0)} | "
                    f"Admin1: {item.get('admin1_name', '')} | "
                    f"Period: {item.get('reference_period_start', '')[:10]} to "
                    f"{item.get('reference_period_end', '')[:10]}"
                ),
                "latitude": float(lat),
                "longitude": float(lon),
                "country": item.get("location_name"),
                "severity": severity,
                "radius_km": 50.0,   # approximate affected radius
                "url": None,
                "expires_at": item.get("reference_period_end"),
            })
        logger.debug("hapi.conflict_events", count=len(results))
        return results

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=5, max=30))
    async def _fetch_food_security(
        self, client: httpx.AsyncClient
    ) -> list[dict[str, Any]]:
        """
        Food security data — IPC phase scores by admin region.

        High IPC phase = humanitarian food emergency = cargo demand signal.
        Only IPC phases 3+ (Crisis and above) are relevant for routing.
        """
        resp = await client.get(
            "/api/v1/food/food-security",
            params={
                "app_identifier": APP_ID,
                "output_format": "json",
                "limit": PAGE_SIZE,
                "ipc_phase_code": "3:OR:ipc_phase_code=4:OR:ipc_phase_code=5",
            },
        )
        resp.raise_for_status()
        data = resp.json().get("data", [])

        now = datetime.now(timezone.utc).isoformat()
        results = []
        for item in data:
            # Food security records have location but not always exact lat/lon;
            # skip entries without coordinates
            lat = item.get("latitude")
            lon = item.get("longitude")
            if lat is None or lon is None:
                continue

            ipc_label = item.get("ipc_phase_name", "")
            severity = _SEVERITY.get(ipc_label, 0.5)
            population = item.get("population_in_phase", 0) or 0

            results.append({
                "timestamp": now,
                "event_type": "food_insecurity",
                "source": "hapi",
                "title": f"Food Insecurity ({ipc_label}) — {item.get('location_name', '')}",
                "description": (
                    f"IPC Phase: {ipc_label} | "
                    f"Population affected: {population:,} | "
                    f"Admin1: {item.get('admin1_name', '')} | "
                    f"Reference: {item.get('reference_period_start', '')[:10]}"
                ),
                "latitude": float(lat),
                "longitude": float(lon),
                "country": item.get("location_name"),
                "severity": severity,
                "radius_km": 100.0,
                "url": None,
                "expires_at": item.get("reference_period_end"),
            })
        logger.debug("hapi.food_security", count=len(results))
        return results

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=5, max=30))
    async def _fetch_idps(
        self, client: httpx.AsyncClient
    ) -> list[dict[str, Any]]:
        """
        Internally displaced persons (IDPs) data.

        Mass displacement = active humanitarian corridor = high cargo demand.
        """
        resp = await client.get(
            "/api/v1/population-social/idps",
            params={
                "app_identifier": APP_ID,
                "output_format": "json",
                "limit": PAGE_SIZE,
            },
        )
        resp.raise_for_status()
        data = resp.json().get("data", [])

        now = datetime.now(timezone.utc).isoformat()
        results = []
        for item in data:
            lat = item.get("latitude")
            lon = item.get("longitude")
            if lat is None or lon is None:
                continue

            idp_count = item.get("individuals", 0) or 0
            # Scale severity by displacement size: >1M = max severity
            severity = min(1.0, idp_count / 1_000_000)

            results.append({
                "timestamp": now,
                "event_type": "displacement",
                "source": "hapi",
                "title": f"Displacement Crisis — {item.get('location_name', '')}",
                "description": (
                    f"IDPs: {idp_count:,} | "
                    f"Admin1: {item.get('admin1_name', '')} | "
                    f"Reference: {item.get('reference_period_start', '')[:10]}"
                ),
                "latitude": float(lat),
                "longitude": float(lon),
                "country": item.get("location_name"),
                "severity": severity,
                "radius_km": 200.0,   # displacement affects a wide area
                "url": None,
                "expires_at": item.get("reference_period_end"),
            })
        logger.debug("hapi.idps", count=len(results))
        return results
