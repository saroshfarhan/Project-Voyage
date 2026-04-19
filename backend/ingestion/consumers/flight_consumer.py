"""
Flight positions Kafka consumer — reads from Redpanda, writes to TimescaleDB.

OpenSky returns ~10k–15k aircraft per poll, all published as individual
messages to the `flight_positions` topic. We batch-insert the whole
snapshot at once (BATCH_SIZE=500) to keep DB round-trips low.

Same pattern as vessel_consumer — see that file for architecture notes.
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
from app.schemas.flight import FlightPositionIn
from app.services.flight_service import bulk_upsert_flight_positions

logger = structlog.get_logger()
settings = get_settings()

BATCH_SIZE = 500         # OpenSky sends large snapshots — bigger batch is fine
FLUSH_INTERVAL = 10.0    # flights update less frequently than vessels
CONSUMER_GROUP = "voyage-flight-db-writer"


async def run() -> None:
    """Long-running consumer loop with automatic reconnect."""
    while True:
        try:
            await _consume_loop()
        except KafkaConnectionError as exc:
            logger.warning("flight_consumer.kafka_disconnected", error=str(exc))
            await asyncio.sleep(5)
        except Exception as exc:
            logger.error("flight_consumer.fatal", error=str(exc))
            await asyncio.sleep(10)


async def _consume_loop() -> None:
    consumer = AIOKafkaConsumer(
        settings.kafka_topic_flight_positions,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        group_id=CONSUMER_GROUP,
        value_deserializer=lambda b: json.loads(b.decode("utf-8")),
        auto_offset_reset="latest",
        enable_auto_commit=False,
        max_poll_records=BATCH_SIZE,
    )
    await consumer.start()
    logger.info("flight_consumer.started", topic=settings.kafka_topic_flight_positions)

    batch: list[dict] = []
    last_flush = asyncio.get_event_loop().time()
    last_report = asyncio.get_event_loop().time()
    REPORT_INTERVAL = 30.0
    rows_since_report = 0

    try:
        while True:
            records = await consumer.getmany(timeout_ms=1000, max_records=BATCH_SIZE)

            for _tp, messages in records.items():
                for msg in messages:
                    try:
                        validated = FlightPositionIn(**msg.value)
                        batch.append(validated.model_dump())
                    except Exception as exc:
                        logger.warning(
                            "flight_consumer.invalid_message",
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
                logger.debug("flight_consumer.flushed", rows=rows_since_report)
                rows_since_report = 0
                last_report = now

    finally:
        if batch:
            await _flush(batch)
        await consumer.stop()
        logger.info("flight_consumer.stopped")


async def _flush(batch: list[dict]) -> int:
    """Upsert batch to flight_latest and publish positions to Redis. Returns row count."""
    async with AsyncSessionLocal() as db:
        count = await bulk_upsert_flight_positions(db, batch)

    # Publish airborne flights only to the live channel (skip on_ground)
    for pos in batch:
        if pos.get("on_ground"):
            continue
        ts = pos.get("timestamp")
        ts_str = ts.isoformat() if isinstance(ts, datetime) else str(ts or datetime.now(timezone.utc).isoformat())
        payload = {
            "type": "flight",
            "icao24": pos["icao24"],
            "callsign": pos.get("callsign"),
            "lat": pos.get("latitude"),
            "lon": pos.get("longitude"),
            "altitude": pos.get("altitude"),
            "heading": pos.get("heading"),
            "velocity": pos.get("velocity"),
            "ts": ts_str,
        }
        await redis_client.publish(redis_client.CHANNEL_POSITIONS, payload)
    return count
