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
import base64
import json
from datetime import datetime, timezone
from typing import Any

import httpx
import structlog

from app.core.config import get_settings
from ingestion.base import BaseIngestionWorker

logger = structlog.get_logger()
settings = get_settings()

HAPI_BASE = "https://hapi.humdata.org"
PAGE_SIZE = 10_000               # HAPI max page size


def _build_app_identifier() -> str:
    """
    Build the HAPI app_identifier query parameter.

    HAPI requires base64("app_name:email") — a plain string returns
    {"error": "Invalid app identifier"} with a 403.

    Falls back to a bare app name if no email is configured (will still
    return 403 from HAPI, but allows the worker to start cleanly).
    """
    app  = settings.hapi_app_name or "project-voyage"
    email = settings.hapi_email
    raw = f"{app}:{email}" if email else app
    return base64.b64encode(raw.encode()).decode()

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
        """
        Fetch from all HAPI endpoints and return normalised records.

        Each endpoint is fetched independently — a failure on one (e.g. the
        conflict-event API returning 5xx) does not prevent the others from
        loading. Errors are logged at WARNING level; the cron schedule will
        retry on the next 6-hour tick.
        """
        records: list[dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=30, base_url=HAPI_BASE) as client:
            for fetcher, name in (
                (self._fetch_conflict_events, "conflict_events"),
                (self._fetch_food_security,   "food_security"),
                (self._fetch_idps,            "idps"),
            ):
                try:
                    records.extend(await fetcher(client))
                except Exception as exc:
                    logger.warning("hapi.fetch_error", endpoint=name, error=str(exc))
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

    async def _fetch_conflict_events(
        self, client: httpx.AsyncClient
    ) -> list[dict[str, Any]]:
        """Armed conflict events — locations, types, fatalities."""
        resp = await client.get(
            "/api/v1/coordination-context/conflict-event",
            params={
                "app_identifier": _build_app_identifier(),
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
                "app_identifier": _build_app_identifier(),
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

    async def _fetch_idps(
        self, client: httpx.AsyncClient
    ) -> list[dict[str, Any]]:
        """
        Refugees & displaced persons data (UNHCR via HAPI).

        Mass displacement = active humanitarian corridor = high cargo demand.
        Endpoint changed from /population-social/idps → /affected-people/refugees
        in the current HAPI API version.
        """
        resp = await client.get(
            "/api/v1/affected-people/refugees",
            params={
                "app_identifier": _build_app_identifier(),
                "output_format": "json",
                "limit": PAGE_SIZE,
            },
        )
        resp.raise_for_status()
        data = resp.json().get("data", [])

        # The refugees endpoint is demographic (no lat/lon per record).
        # Aggregate total refugee population per country and map to a known
        # representative coordinate so the risk model can use the signal.
        # Country centroids (lat, lon) for the highest-displacement nations.
        _CENTROIDS: dict[str, tuple[float, float]] = {
            "AFG": (33.93, 67.71), "SYR": (34.80, 38.99), "UKR": (49.00, 31.00),
            "VEN": (6.42, -66.59), "SSD": (7.86, 29.69), "MMR": (17.08, 96.97),
            "SOM": (5.15, 46.20), "COD": (-4.03, 21.76), "SDN": (15.55, 32.53),
            "ETH": (9.15, 40.49), "NGA": (9.08, 8.67),  "YEM": (15.55, 48.52),
            "IRQ": (33.22, 43.68), "CAF": (6.61, 20.94), "HTI": (18.97, -72.29),
        }

        now = datetime.now(timezone.utc).isoformat()
        # Aggregate population per country code
        by_country: dict[str, dict] = {}
        for item in data:
            code = item.get("location_code", "")
            if code not in _CENTROIDS:
                continue
            count = item.get("population", 0) or 0
            if code not in by_country:
                by_country[code] = {
                    "name": item.get("location_name", code),
                    "population": 0,
                    "period_end": item.get("reference_period_end"),
                }
            by_country[code]["population"] += count

        results = []
        for code, agg in by_country.items():
            lat, lon = _CENTROIDS[code]
            pop = agg["population"]
            severity = min(1.0, pop / 1_000_000)   # 1M+ refugees → max severity
            results.append({
                "timestamp": now,
                "event_type": "displacement",
                "source": "hapi",
                "title": f"Refugee Crisis — {agg['name']}",
                "description": f"Refugees: {pop:,} | Country: {agg['name']}",
                "latitude": lat,
                "longitude": lon,
                "country": agg["name"],
                "severity": severity,
                "radius_km": 300.0,
                "url": None,
                "expires_at": agg["period_end"],
            })
        logger.debug("hapi.refugees", count=len(results))
        return results
