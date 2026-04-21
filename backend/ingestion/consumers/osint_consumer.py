"""
OSINT / humanitarian events Kafka consumer — reads from Redpanda, writes to TimescaleDB.

Sources feeding this topic:
  - GDELTWorker    (every 15 min) — conflict/political news events
  - HAPIWorker     (every 6 hr)  — food insecurity, displacement, conflict data

Both workers normalise to the same schema and publish to `osint_events`.
This consumer persists everything to the `geopolitical_events` hypertable,
which has a 90-day retention policy (set in migration 0002).

Low volume — GDELTWorker produces ~100–500 events per batch; HAPI produces
~1k–5k events per 6-hour pull. No aggressive batching needed; a small batch
size keeps the table fresh without DB round-trip overhead.
"""
import asyncio
import json

import structlog
from aiokafka import AIOKafkaConsumer
from aiokafka.errors import KafkaConnectionError

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal

logger = structlog.get_logger()
settings = get_settings()

BATCH_SIZE = 100
FLUSH_INTERVAL = 15.0
CONSUMER_GROUP = "voyage-osint-db-writer"


async def run() -> None:
    """Long-running consumer loop with automatic reconnect."""
    while True:
        try:
            await _consume_loop()
        except KafkaConnectionError as exc:
            logger.warning("osint_consumer.kafka_disconnected", error=str(exc))
            await asyncio.sleep(5)
        except Exception as exc:
            logger.error("osint_consumer.fatal", error=str(exc))
            await asyncio.sleep(10)


async def _consume_loop() -> None:
    consumer = AIOKafkaConsumer(
        settings.kafka_topic_osint_events,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        group_id=CONSUMER_GROUP,
        value_deserializer=lambda b: json.loads(b.decode("utf-8")),
        auto_offset_reset="earliest",
        enable_auto_commit=False,
        max_poll_records=BATCH_SIZE,
    )
    await consumer.start()
    logger.info("osint_consumer.started", topic=settings.kafka_topic_osint_events)

    batch: list[dict] = []
    last_flush = asyncio.get_event_loop().time()
    last_report = asyncio.get_event_loop().time()
    REPORT_INTERVAL = 60.0
    rows_since_report = 0

    try:
        while True:
            records = await consumer.getmany(timeout_ms=1000, max_records=BATCH_SIZE)

            for _tp, messages in records.items():
                for msg in messages:
                    try:
                        batch.append(msg.value)
                    except Exception as exc:
                        logger.warning(
                            "osint_consumer.invalid_message",
                            error=str(exc),
                            raw=str(msg.value)[:200],
                        )

            now = asyncio.get_event_loop().time()
            should_flush = len(batch) >= BATCH_SIZE or (now - last_flush) >= FLUSH_INTERVAL

            if should_flush and batch:
                rows_since_report += await _flush(batch)
                await consumer.commit()
                batch = []
                last_flush = now

            if rows_since_report > 0 and (now - last_report) >= REPORT_INTERVAL:
                logger.info("osint_consumer.flushed", rows=rows_since_report)
                rows_since_report = 0
                last_report = now

    finally:
        if batch:
            await _flush(batch)
        await consumer.stop()
        logger.info("osint_consumer.stopped")


async def _flush(batch: list[dict]) -> int:
    """Write a batch of OSINT events to the geopolitical_events hypertable."""
    if not batch:
        return 0
    async with AsyncSessionLocal() as db:
        count = await _insert_events(db, batch)
    return count


async def _insert_events(db, batch: list[dict]) -> int:
    from datetime import datetime, timezone
    from sqlalchemy import text

    def _parse_dt(val) -> "datetime | None":
        """Coerce ISO string or epoch-ms to datetime; pass through datetime unchanged."""
        if val is None:
            return None
        if isinstance(val, datetime):
            return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
        if isinstance(val, (int, float)):
            return datetime.fromtimestamp(val / 1000, tz=timezone.utc)
        if isinstance(val, str):
            try:
                dt = datetime.fromisoformat(val)
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            except ValueError:
                return None
        return None

    rows = [
        {
            "timestamp": _parse_dt(r.get("timestamp")),
            "event_type": r.get("event_type", "unknown")[:100],
            "source": r.get("source", "unknown")[:50],
            "title": (r.get("title") or "")[:500],
            "description": r.get("description"),
            "latitude": r.get("latitude"),
            "longitude": r.get("longitude"),
            "country": (r.get("country") or "")[:100] or None,
            "severity": r.get("severity"),
            "radius_km": r.get("radius_km"),
            "url": (r.get("url") or "")[:1000] or None,
            "expires_at": _parse_dt(r.get("expires_at")),
        }
        for r in batch
        if r.get("timestamp") and r.get("title")  # skip malformed records
    ]

    if not rows:
        return 0

    await db.execute(
        text("""
            INSERT INTO geopolitical_events (
                timestamp, event_type, source, title, description,
                latitude, longitude, country, severity, radius_km, url, expires_at
            ) VALUES (
                :timestamp, :event_type, :source, :title, :description,
                :latitude, :longitude, :country, :severity, :radius_km, :url, :expires_at
            )
            ON CONFLICT DO NOTHING
        """),
        rows,
    )
    await db.commit()
    return len(rows)
