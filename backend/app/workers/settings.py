"""
ARQ worker settings — job functions, cron schedule, Redis connection.

Cron schedule:
  ingest_flights   every hour     — polls OpenSky (anonymous: ~400 credits/day → 24 calls/day)
  ingest_weather   every hour     — polls Open-Meteo for all shipping lane waypoints
  ingest_osint     every 15 min   — fetches latest GDELT conflict events
  ingest_hapi      every 6 hours  — fetches HAPI humanitarian data (food security,
                                    displacement, conflict events)

After each successful fetch, the worker records the UTC timestamp in Redis
under voyage:last_fetch:{source} so the /health/freshness endpoint (and any
UI freshness badge) can show how stale each data source is, even after a
worker restart.

Vessel ingestion is NOT a cron job — it runs as a persistent WebSocket connection
via AISStreamWorker in workers/main.py alongside the Kafka consumers.

The cron jobs only PUBLISH to Redpanda.
Writing to TimescaleDB is handled by the Kafka consumers running alongside
the ARQ worker in the same process (see workers/main.py).
"""
import asyncio

from arq.connections import RedisSettings
from arq.cron import cron

from app.core.config import get_settings

_settings = get_settings()


# ── Lifecycle hooks ───────────────────────────────────────────────────────────

async def _eager_fetch(ctx: dict) -> None:
    """
    Run every ingest job once immediately on worker startup.

    This ensures the UI always has fresh data from the moment the app boots,
    regardless of where we are in the cron schedule (e.g. flights are only
    fetched hourly — without this, a fresh deploy could show empty panels for
    up to 59 minutes).

    Errors are logged per-source and never propagate — one failing API should
    not prevent the others from loading.
    """
    log = ctx["logger"]
    log.info("worker.eager_fetch.starting")

    # Run all sources concurrently; capture exceptions so one failure
    # doesn't cancel the rest.
    results = await asyncio.gather(
        ingest_flights(ctx),
        ingest_weather(ctx),
        ingest_osint(ctx),
        ingest_hapi(ctx),
        ingest_usgs(ctx),
        ingest_disasters(ctx),
        return_exceptions=True,
    )

    names = ("flights", "weather", "osint", "hapi", "usgs", "eonet")
    for name, result in zip(names, results):
        if isinstance(result, Exception):
            log.warning("worker.eager_fetch.failed", source=name, error=str(result))
        else:
            log.info("worker.eager_fetch.done", source=name, result=result)


async def startup(ctx: dict) -> None:
    import structlog
    from app.core.logging import setup_logging
    setup_logging(debug=_settings.debug)
    ctx["logger"] = structlog.get_logger()
    ctx["logger"].info("worker.startup")

    # Fire-and-forget: populate all data sources immediately so the UI is
    # never empty after a fresh deploy or worker restart.
    asyncio.create_task(_eager_fetch(ctx))


async def shutdown(ctx: dict) -> None:
    from app.core import redis as redis_client
    await redis_client.close()
    ctx["logger"].info("worker.shutdown")


# ── Cron job functions ────────────────────────────────────────────────────────

async def ingest_flights(ctx: dict) -> str:
    """Poll OpenSky Network → publish flight positions to Redpanda."""
    from ingestion.flights.opensky_worker import OpenSkyWorker
    from app.core.redis import record_fetch
    worker = OpenSkyWorker()
    records = await worker.fetch()
    if records:
        await worker.publish(records)
        await record_fetch("opensky")
    return f"flights: {len(records)} records published"


async def ingest_weather(ctx: dict) -> str:
    """Fetch weather for all shipping lane points → publish to Redpanda."""
    from ingestion.weather.openmeteo_worker import OpenMeteoWorker
    from app.core.redis import record_fetch
    worker = OpenMeteoWorker()
    records = await worker.fetch()
    await worker.publish(records)
    if records:
        await record_fetch("openmeteo")
    return f"weather: {len(records)} records published"


async def ingest_osint(ctx: dict) -> str:
    """Fetch latest GDELT events → publish to Redpanda."""
    from ingestion.osint.gdelt_worker import GDELTWorker
    from app.core.redis import record_fetch
    worker = GDELTWorker()
    records = await worker.fetch()
    await worker.publish(records)
    if records:
        await record_fetch("gdelt")
    return f"osint.gdelt: {len(records)} records published"


async def ingest_hapi(ctx: dict) -> str:
    """Fetch HAPI humanitarian data (food security, IDPs, conflict) → publish to Redpanda."""
    from ingestion.osint.hapi_worker import HAPIWorker
    from app.core.redis import record_fetch
    worker = HAPIWorker()
    records = await worker.fetch()
    await worker.publish(records)
    if records:
        await record_fetch("hapi")
    return f"osint.hapi: {len(records)} records published"


async def ingest_usgs(ctx: dict) -> str:
    """Fetch USGS earthquake events (M4.5+, past 7 days) → publish to Redpanda."""
    from ingestion.osint.usgs_worker import USGSWorker
    from app.core.redis import record_fetch
    worker = USGSWorker()
    records = await worker.fetch()
    await worker.publish(records)
    if records:
        await record_fetch("usgs")
    return f"osint.usgs: {len(records)} records published"


async def ingest_disasters(ctx: dict) -> str:
    """Fetch NASA EONET natural disaster events (cyclones, floods, etc.) → publish to Redpanda."""
    from ingestion.osint.eonet_worker import EONETWorker
    from app.core.redis import record_fetch
    worker = EONETWorker()
    records = await worker.fetch()
    await worker.publish(records)
    if records:
        await record_fetch("eonet")
    return f"osint.eonet: {len(records)} records published"


# ── ARQ WorkerSettings ────────────────────────────────────────────────────────

class WorkerSettings:
    functions = [ingest_flights, ingest_weather, ingest_osint, ingest_hapi, ingest_usgs, ingest_disasters]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(_settings.redis_url)
    max_jobs = 10
    job_timeout = 300  # seconds before a job is considered hung

    cron_jobs = [
        # Vessel ingestion is handled by AISStreamWorker (persistent WebSocket),
        # not a cron job — see workers/main.py.
        cron(ingest_flights, minute={0}),                   # top of every hour (24/day)
        cron(ingest_weather, minute={30}),                  # :30 past every hour (24/day)
        cron(ingest_osint,   minute={0, 15, 30, 45}),      # every 15 minutes
        cron(ingest_hapi,      hour={0, 6, 12, 18}, minute={0}),   # every 6 hours
        cron(ingest_usgs,      hour={0, 6, 12, 18}, minute={20}),  # every 6 hours (staggered)
        cron(ingest_disasters, hour={0, 6, 12, 18}, minute={40}),  # every 6 hours (staggered)
    ]
