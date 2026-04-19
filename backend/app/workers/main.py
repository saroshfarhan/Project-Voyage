"""
Worker process entry point.

Runs five things concurrently in a single asyncio event loop:
  1. ARQ worker          — executes cron jobs (flight/weather/osint/hapi ingestion)
  2. AISstream worker    — persistent WebSocket → publishes to vessel_positions topic
  3. Vessel consumer     — reads vessel_positions from Redpanda → writes to TimescaleDB
  4. Flight consumer     — reads flight_positions from Redpanda → upserts to flight_latest
  5. OSINT consumer      — reads osint_events from Redpanda → writes to geopolitical_events

Why one process instead of four containers?
  For dev and demo environments, fewer containers = less overhead.
  All four are I/O-bound and asyncio-native, so they share a single
  event loop without competing for CPU. In production you'd split these
  into separate deployments with independent scaling.

Why isn't vessel ingestion an ARQ cron job like flights?
  OpenSky (flights) is a REST API — we poll every minute, classic cron pattern.
  AISstream is a WebSocket push feed — it stays connected and streams positions
  continuously. A cron job would connect/disconnect every minute, losing the
  stream. It needs to run forever as a persistent asyncio task.
"""
import asyncio
import signal

import structlog
from arq import Worker

from app.core.logging import setup_logging
from app.core.config import get_settings
from app.workers.settings import WorkerSettings
from ingestion.consumers import vessel_consumer, flight_consumer, osint_consumer
from ingestion.ais.aisstream_worker import AISStreamWorker

settings = get_settings()
setup_logging(debug=settings.debug)
logger = structlog.get_logger()


async def main() -> None:
    logger.info("worker_process.starting")

    loop = asyncio.get_running_loop()
    tasks: list[asyncio.Task] = []  # type: ignore[type-arg]

    def _shutdown(sig: signal.Signals) -> None:
        logger.info("worker_process.signal_received", signal=sig.name)
        for t in tasks:
            t.cancel()

    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, _shutdown, sig)

    arq_worker = Worker(
        functions=WorkerSettings.functions,
        cron_jobs=WorkerSettings.cron_jobs,
        on_startup=WorkerSettings.on_startup,
        on_shutdown=WorkerSettings.on_shutdown,
        redis_settings=WorkerSettings.redis_settings,
        max_jobs=WorkerSettings.max_jobs,
        job_timeout=WorkerSettings.job_timeout,
    )

    async def run_arq() -> None:
        await arq_worker.async_run()

    aisstream = AISStreamWorker()

    tasks = [
        asyncio.create_task(run_arq(),               name="arq-worker"),
        asyncio.create_task(aisstream.run(),         name="aisstream-worker"),
        asyncio.create_task(vessel_consumer.run(),   name="vessel-consumer"),
        asyncio.create_task(flight_consumer.run(),   name="flight-consumer"),
        asyncio.create_task(osint_consumer.run(),    name="osint-consumer"),
    ]

    logger.info("worker_process.started", tasks=[t.get_name() for t in tasks])

    try:
        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        logger.info("worker_process.stopping")
    except Exception as exc:
        logger.error("worker_process.fatal", error=str(exc))
        raise


if __name__ == "__main__":
    asyncio.run(main())
