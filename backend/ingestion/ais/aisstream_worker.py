"""
AIS vessel tracking — AISstream.io WebSocket feed.

Why AISstream instead of AISHub?
  AISHub requires you to physically operate an AIS radio receiver, register
  its GPS coordinates and hardware, and contribute data to their network.
  AISstream.io is a no-hardware-required service — sign up at
  https://aisstream.io for a free API key.

Architecture:
  Unlike REST polling, AISstream pushes position reports via WebSocket as
  vessels transmit. We subscribe to major shipping lane bounding boxes,
  accumulate records, and batch-publish to Redpanda — the rest of the
  pipeline (consumer → TimescaleDB → Redis → WebSocket) is unchanged.

  This worker runs as a persistent asyncio task in workers/main.py,
  NOT as an ARQ cron job (cron = short-lived; this needs to run forever).

Free tier limits:
  Generous — covers global AIS with no station requirement.
  Subscribing to shipping lane bounding boxes rather than the whole world
  keeps traffic manageable on the free tier.
"""
import asyncio
import json
import math
import random
from datetime import datetime, timezone
from typing import Any

import structlog
import websockets
from aiokafka import AIOKafkaProducer

from app.core.config import get_settings

logger = structlog.get_logger()
settings = get_settings()

AISSTREAM_URL = "wss://stream.aisstream.io/v0/stream"

# Major shipping lane bounding boxes: [[lat_min, lon_min], [lat_max, lon_max]]
# Subscribe only to these to avoid overwhelming the free tier.
SHIPPING_LANE_BOXES = [
    [[0.0, 98.0], [6.0, 106.0]],      # Strait of Malacca
    [[49.0, -6.0], [52.0, 5.0]],      # English Channel
    [[30.0, -6.0], [47.0, 37.0]],     # Mediterranean Sea
    [[11.0, 32.0], [30.0, 44.0]],     # Red Sea
    [[22.0, 48.0], [30.0, 60.0]],     # Persian Gulf / Strait of Hormuz
    [[1.0, 103.0], [2.0, 105.0]],     # Singapore Strait
    [[-35.5, 17.0], [-28.0, 22.0]],   # Cape of Good Hope
    [[8.0, -16.0], [15.0, 5.0]],      # Gulf of Guinea / West Africa
    [[22.0, -98.0], [31.0, -80.0]],   # Gulf of Mexico
    [[38.0, -77.0], [42.0, -70.0]],   # US East Coast ports
    [[-6.0, 106.0], [4.0, 116.0]],    # Java Sea / Indonesian waters
]

BATCH_SIZE = 100         # flush to Kafka after this many messages
FLUSH_INTERVAL = 10.0    # also flush every N seconds even if batch isn't full

# Reconnect backoff — AISstream free tier: ~10 connection requests/min.
# Starting at 15 s keeps us safely under that limit even in rapid crash loops.
_RECONNECT_BASE = 15.0   # seconds before first retry
_RECONNECT_MAX  = 300.0  # cap at 5 minutes
_STABLE_AFTER   = 60.0   # reset backoff if connection survived this long

# NavigationalStatus code → human-readable string
_NAV_STATUS = {
    0: "underway",
    1: "at_anchor",
    2: "not_under_command",
    3: "restricted_manoeuvrability",
    5: "moored",
    6: "aground",
    7: "engaged_in_fishing",
    8: "sailing",
}


class AISStreamWorker:
    """
    Long-running WebSocket consumer for AISstream.io.

    Call `await worker.run()` as an asyncio task — it never returns normally,
    reconnecting automatically if the WebSocket drops.
    """

    source_name = "aisstream"

    async def run(self) -> None:
        """
        Outer reconnect loop — runs forever, reconnects with exponential backoff.

        Backoff resets to the base delay whenever a connection stays healthy for
        at least _STABLE_AFTER seconds, so a brief outage doesn't leave us
        waiting 5 minutes once the feed recovers.
        """
        logger.info("aisstream.starting")
        delay = _RECONNECT_BASE
        while True:
            connected_at = asyncio.get_event_loop().time()
            try:
                await self._connect_and_stream()
            except asyncio.CancelledError:
                logger.info("aisstream.cancelled")
                raise
            except Exception as exc:
                elapsed = asyncio.get_event_loop().time() - connected_at
                if elapsed >= _STABLE_AFTER:
                    # Connection was healthy — reset backoff
                    delay = _RECONNECT_BASE
                logger.warning(
                    "aisstream.disconnected",
                    error=str(exc),
                    reconnect_in=delay,
                )
                await asyncio.sleep(delay)
                # Double the delay for the next failure, capped at max
                delay = min(delay * 2, _RECONNECT_MAX)

    async def _connect_and_stream(self) -> None:
        if not settings.aisstream_api_key:
            logger.warning(
                "aisstream.no_api_key",
                msg="Streaming mock vessel data — set AISSTREAM_API_KEY in .env",
            )
            await self._mock_stream()
            return

        subscribe_msg = json.dumps({
            "APIKey": settings.aisstream_api_key,
            "BoundingBoxes": SHIPPING_LANE_BOXES,
            "FilterMessageTypes": ["PositionReport"],
        })

        # Keep one Kafka producer alive for the duration of this WebSocket session
        producer = AIOKafkaProducer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            value_serializer=lambda v: json.dumps(v, default=str).encode(),
        )
        await producer.start()

        try:
            async with websockets.connect(
                AISSTREAM_URL,
                ping_interval=30,
                ping_timeout=10,
                open_timeout=20,
            ) as ws:
                await ws.send(subscribe_msg)
                logger.info("aisstream.connected", boxes=len(SHIPPING_LANE_BOXES))

                batch: list[dict] = []
                last_flush = asyncio.get_event_loop().time()

                async for raw in ws:
                    try:
                        record = self._normalize(json.loads(raw))
                        if record:
                            batch.append(record)
                    except Exception as exc:
                        logger.warning("aisstream.parse_error", error=str(exc))
                        continue

                    now = asyncio.get_event_loop().time()
                    if len(batch) >= BATCH_SIZE or (
                        batch and (now - last_flush) >= FLUSH_INTERVAL
                    ):
                        await self._publish(producer, batch)
                        batch = []
                        last_flush = now

                # Flush remainder when the WebSocket closes
                if batch:
                    await self._publish(producer, batch)

        finally:
            await producer.stop()

    async def _publish(self, producer: AIOKafkaProducer, batch: list[dict]) -> None:
        """Send a batch of normalised records to the vessel_positions Kafka topic."""
        for record in batch:
            await producer.send(settings.kafka_topic_vessel_positions, record)
        # Record successful flush so /health/freshness knows data is live
        try:
            from app.core.redis import record_fetch
            await record_fetch("aisstream")
        except Exception:
            pass  # never let Redis bookkeeping kill the ingestion stream

    def _normalize(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """
        Convert an AISstream PositionReport message into our internal schema.

        Returns None for messages that should be skipped (wrong type, missing
        coordinates, or MMSI = 0).
        """
        if msg.get("MessageType") != "PositionReport":
            return None

        meta: dict = msg.get("MetaData", {})
        pos: dict = msg.get("Message", {}).get("PositionReport", {})

        mmsi = str(meta.get("MMSI", "")).strip()
        if not mmsi or mmsi == "0":
            return None

        # Latitude/Longitude appear in both MetaData and the inner PositionReport;
        # prefer the inner report as it's more precise.
        lat = pos.get("Latitude") or meta.get("latitude")
        lon = pos.get("Longitude") or meta.get("longitude")
        if lat is None or lon is None:
            return None

        # time_utc format: "2024-01-15 10:30:00 +0000 UTC"
        time_str = meta.get("time_utc", "")
        try:
            ts = (
                datetime.strptime(time_str[:19], "%Y-%m-%d %H:%M:%S")
                .replace(tzinfo=timezone.utc)
                .isoformat()
            )
        except (ValueError, TypeError):
            ts = datetime.now(timezone.utc).isoformat()

        # TrueHeading 511 = "not available"; Cog 360.0 = "not available"
        heading_raw = pos.get("TrueHeading", 511)
        cog_raw = pos.get("Cog", 360.0)
        sog_raw = pos.get("Sog", 0.0)

        return {
            "timestamp": ts,
            "mmsi": mmsi,
            "vessel_name": (meta.get("ShipName") or "").strip() or None,
            "vessel_type": None,  # PositionReport has no type; StaticReport does
            "latitude": float(lat),
            "longitude": float(lon),
            "speed": float(sog_raw) if sog_raw else None,
            "heading": float(heading_raw) if heading_raw != 511 else None,
            "course": float(cog_raw) if cog_raw < 360.0 else None,
            "status": _NAV_STATUS.get(pos.get("NavigationalStatus", 15)),
            "destination": None,  # only in StaticReport
            "draught": None,      # only in StaticReport
            "source": "aisstream",
        }

    async def _mock_stream(self) -> None:
        """
        Emit realistic mock vessel positions every 60 s when no API key is set.

        Vessels move along their headings with slight random drift — useful for
        frontend testing without a real API key.
        """
        # Seed vessels on major shipping routes
        _vessels: list[dict[str, Any]] = [
            {"mmsi": "477123450", "name": "YANG MING WITNESS",  "type": "Container",
             "lat":  4.5, "lon":  99.5, "hdg": 140.0, "spd": 14.0, "dest": "SGSIN"},
            {"mmsi": "636014789", "name": "MSC GENEVA",          "type": "Container",
             "lat": 15.8, "lon":  41.2, "hdg": 345.0, "spd": 16.0, "dest": "EGPSD"},
            {"mmsi": "244820000", "name": "ATLANTIC SKY",        "type": "Cargo",
             "lat": 50.8, "lon":   1.5, "hdg":  55.0, "spd": 12.0, "dest": "NLRTM"},
            {"mmsi": "471123456", "name": "CRUDE ENERGY",        "type": "Tanker",
             "lat": 26.5, "lon":  54.0, "hdg": 220.0, "spd": 10.0, "dest": "AEDXB"},
            {"mmsi": "248456789", "name": "MV POSEIDON",         "type": "Cargo",
             "lat": 37.9, "lon":  12.4, "hdg":  90.0, "spd": 13.0, "dest": "TRTRI"},
            {"mmsi": "636018321", "name": "CAPE PIONEER",        "type": "Tanker",
             "lat": -33.9, "lon": 18.4, "hdg": 175.0, "spd": 11.5, "dest": "SGSIN"},
            {"mmsi": "566543210", "name": "AFRICA STAR",         "type": "Cargo",
             "lat":  5.5, "lon":  -0.2, "hdg": 270.0, "spd":  9.0, "dest": "GHTEM"},
            {"mmsi": "367045310", "name": "GULF TRADER",         "type": "Tanker",
             "lat": 28.5, "lon": -89.5, "hdg":  45.0, "spd":  8.5, "dest": "USMSY"},
            {"mmsi": "565123987", "name": "PACIFIC BREEZE",      "type": "Container",
             "lat":  2.1, "lon": 104.5, "hdg": 270.0, "spd": 18.0, "dest": "SGSIN"},
            {"mmsi": "319045000", "name": "CAYMAN SPIRIT",       "type": "Tanker",
             "lat": 25.7, "lon":  57.0, "hdg":  95.0, "spd":  9.5, "dest": "INMBR"},
        ]

        producer = AIOKafkaProducer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            value_serializer=lambda v: json.dumps(v, default=str).encode(),
        )
        await producer.start()

        try:
            while True:
                now = datetime.now(timezone.utc).isoformat()
                for v in _vessels:
                    # Advance position: ~1 knot ≈ 0.0003° lat/lon per second × 60s
                    step = v["spd"] * 0.0003
                    v["lat"] = max(-85.0, min(85.0,
                        v["lat"] + math.cos(math.radians(v["hdg"])) * step
                        + random.uniform(-0.002, 0.002)
                    ))
                    v["lon"] = (
                        (v["lon"] + math.sin(math.radians(v["hdg"])) * step
                         + random.uniform(-0.002, 0.002) + 180) % 360
                    ) - 180

                    record = {
                        "timestamp": now,
                        "mmsi": v["mmsi"],
                        "vessel_name": v["name"],
                        "vessel_type": v["type"],
                        "latitude": round(v["lat"], 5),
                        "longitude": round(v["lon"], 5),
                        "speed": round(v["spd"] + random.uniform(-0.5, 0.5), 1),
                        "heading": round((v["hdg"] + random.uniform(-2.0, 2.0)) % 360, 1),
                        "course": round((v["hdg"] + random.uniform(-2.0, 2.0)) % 360, 1),
                        "status": "underway",
                        "destination": v["dest"],
                        "draught": None,
                        "source": "mock",
                    }
                    await producer.send(settings.kafka_topic_vessel_positions, record)

                logger.debug("aisstream.mock_published", count=len(_vessels))
                await asyncio.sleep(60.0)  # 1-minute update cycle (mimics real AIS)
        finally:
            await producer.stop()
