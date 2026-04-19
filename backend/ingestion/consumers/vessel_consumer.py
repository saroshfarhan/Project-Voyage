"""
Vessel positions Kafka consumer — reads from Redpanda, writes to TimescaleDB.

Data flow:
  AISHubWorker (cron)
    → publishes JSON to Redpanda topic `vessel_positions`
      → this consumer reads + validates each message
        → bulk-inserts into vessel_tracks hypertable
          → publishes lightweight payload to Redis channel `voyage:live:positions`
            → WebSocket handler broadcasts to all connected browsers

Batching strategy:
  Rather than one DB INSERT per Kafka message, we accumulate up to
  BATCH_SIZE records OR flush every FLUSH_INTERVAL_SECONDS — whichever
  comes first. This keeps DB round-trips low even during high-throughput bursts
  while ensuring the UI sees updates within a few seconds at most.
"""
import asyncio
import json
from datetime import datetime, timezone

import structlog
from aiokafka import AIOKafkaConsumer
from aiokafka.errors import KafkaConnectionError

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core import redis as redis_client
from app.schemas.vessel import VesselPositionIn
from app.services.vessel_service import bulk_insert_vessel_positions

logger = structlog.get_logger()
settings = get_settings()

BATCH_SIZE = 50          # flush to DB after this many messages
FLUSH_INTERVAL = 5.0     # also flush every N seconds even if batch isn't full
CONSUMER_GROUP = "voyage-vessel-db-writer"


async def run() -> None:
    """
    Long-running consumer loop. Designed to be run as an asyncio task.

    Reconnects automatically on KafkaConnectionError so a Redpanda restart
    (common during local dev) doesn't kill the whole worker process.
    """
    while True:
        try:
            await _consume_loop()
        except KafkaConnectionError as exc:
            logger.warning("vessel_consumer.kafka_disconnected", error=str(exc))
            await asyncio.sleep(5)  # wait before reconnecting
        except Exception as exc:
            logger.error("vessel_consumer.fatal", error=str(exc))
            await asyncio.sleep(10)


async def _consume_loop() -> None:
    consumer = AIOKafkaConsumer(
        settings.kafka_topic_vessel_positions,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        group_id=CONSUMER_GROUP,
        value_deserializer=lambda b: json.loads(b.decode("utf-8")),
        auto_offset_reset="latest",   # on first start, only process new messages
        enable_auto_commit=False,     # we commit manually after successful DB write
        max_poll_records=BATCH_SIZE,
    )
    await consumer.start()
    logger.info("vessel_consumer.started", topic=settings.kafka_topic_vessel_positions)

    batch: list[dict] = []
    last_flush = asyncio.get_event_loop().time()
    # Reporting timer is independent of the flush timer.
    # During backlog catch-up, dozens of size-triggered flushes fire in rapid
    # succession — we log ONE summary every REPORT_INTERVAL seconds regardless.
    last_report = asyncio.get_event_loop().time()
    REPORT_INTERVAL = 30.0
    rows_since_report = 0

    try:
        while True:
            records = await consumer.getmany(timeout_ms=1000, max_records=BATCH_SIZE)

            for _tp, messages in records.items():
                for msg in messages:
                    try:
                        validated = VesselPositionIn(**msg.value)
                        batch.append(validated.model_dump())
                    except Exception as exc:
                        logger.warning(
                            "vessel_consumer.invalid_message",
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

            # One summary log per REPORT_INTERVAL — independent of how many
            # batches flushed within that window. DEBUG because this fires
            # every 30 s during normal operation — not useful at INFO.
            if rows_since_report > 0 and (now - last_report) >= REPORT_INTERVAL:
                logger.debug("vessel_consumer.flushed", rows=rows_since_report)
                rows_since_report = 0
                last_report = now

    finally:
        # Flush whatever's left before shutting down
        if batch:
            await _flush(batch)
        await consumer.stop()
        logger.info("vessel_consumer.stopped")


async def _flush(batch: list[dict]) -> int:
    """Write a batch to TimescaleDB and publish positions to Redis. Returns row count."""
    async with AsyncSessionLocal() as db:
        count = await bulk_insert_vessel_positions(db, batch)

    # Publish each position to the Redis live channel so WebSocket clients update
    # (return is at end of function after publishing)
    # We don't publish the full DB record — just what the map needs (lat/lon/mmsi)
    for pos in batch:
        ts = pos.get("timestamp")
        ts_str = ts.isoformat() if isinstance(ts, datetime) else str(ts or datetime.now(timezone.utc).isoformat())
        payload = {
            "type": "vessel",
            "mmsi": pos["mmsi"],
            "vessel_name": pos.get("vessel_name"),
            "vessel_type": pos.get("vessel_type"),
            "lat": pos["latitude"],
            "lon": pos["longitude"],
            "speed": pos.get("speed"),
            "heading": pos.get("heading"),
            "ts": ts_str,
        }
        await redis_client.publish(redis_client.CHANNEL_POSITIONS, payload)
    return count
