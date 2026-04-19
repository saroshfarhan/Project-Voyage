"""
Async Redis client + pub/sub helpers.

Why a module-level singleton?
  Creating a new connection pool on every request is expensive.
  A single pool shared across the process is the correct pattern.
  We initialise it lazily on first use (works in both FastAPI and ARQ workers).

Channel names
  voyage:live:positions  — vessel + flight position updates broadcast to WS clients
  voyage:live:alerts     — risk alerts (Phase 2)

Data-freshness keys
  voyage:last_fetch:{source}  — ISO-8601 UTC timestamp of last successful ingestion run
  Sources: opensky, openmeteo, gdelt, hapi, aisstream

  These keys have no TTL — they persist until overwritten so we always know
  when data was last refreshed, even after a worker restart.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, AsyncIterator

import redis.asyncio as aioredis
import structlog

from app.core.config import get_settings

logger = structlog.get_logger()

_pool: aioredis.Redis | None = None

CHANNEL_POSITIONS = "voyage:live:positions"
CHANNEL_ALERTS = "voyage:live:alerts"

# Key template for last-successful-fetch timestamps
_KEY_LAST_FETCH = "voyage:last_fetch:{source}"


def get_redis() -> aioredis.Redis:
    """
    Return the module-level Redis connection pool, creating it on first call.

    Uses a connection pool (max_connections=20) so concurrent coroutines
    don't all block waiting for a single socket.
    """
    global _pool
    if _pool is None:
        settings = get_settings()
        _pool = aioredis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            max_connections=20,
        )
    return _pool


async def record_fetch(source: str) -> None:
    """
    Record a successful data fetch for the given source.

    Stores the current UTC time under voyage:last_fetch:{source}.
    No TTL — the value persists so the last-known-good timestamp survives
    worker restarts. Overwritten on every successful fetch.

    Args:
        source: short source identifier, e.g. "opensky", "gdelt", "hapi",
                "openmeteo", "aisstream"
    """
    r = get_redis()
    await r.set(
        _KEY_LAST_FETCH.format(source=source),
        datetime.now(timezone.utc).isoformat(),
    )
    logger.debug("redis.last_fetch.recorded", source=source)


async def get_last_fetch(source: str) -> str | None:
    """
    Return the ISO-8601 UTC timestamp of the last successful fetch for
    *source*, or None if that source has never successfully fetched data
    since the Redis instance was last cleared.
    """
    r = get_redis()
    return await r.get(_KEY_LAST_FETCH.format(source=source))


async def get_all_last_fetches(sources: list[str]) -> dict[str, str | None]:
    """
    Bulk-fetch last-fetch timestamps for all given sources in one round-trip.
    Returns a dict of {source: iso_timestamp_or_None}.
    """
    r = get_redis()
    keys = [_KEY_LAST_FETCH.format(source=s) for s in sources]
    values = await r.mget(*keys)
    return dict(zip(sources, values))


async def publish(channel: str, payload: dict[str, Any]) -> None:
    """Serialise payload to JSON and publish to a Redis channel."""
    r = get_redis()
    await r.publish(channel, json.dumps(payload))


async def subscribe_and_yield(channel: str) -> AsyncIterator[dict[str, Any]]:
    """
    Subscribe to a Redis pub/sub channel and yield deserialized messages.

    This is a long-lived async generator used by WebSocket handlers.
    Each WebSocket connection gets its own pubsub object (its own socket
    to Redis) so messages are not dropped when one client is slow.

    Usage:
        async for message in subscribe_and_yield(CHANNEL_POSITIONS):
            await ws.send_json(message)
    """
    r = get_redis()
    pubsub = r.pubsub()
    await pubsub.subscribe(channel)
    logger.debug("redis.pubsub.subscribed", channel=channel)
    try:
        async for raw in pubsub.listen():
            if raw["type"] == "message":
                try:
                    yield json.loads(raw["data"])
                except (json.JSONDecodeError, TypeError):
                    logger.warning("redis.pubsub.bad_json", data=raw["data"])
    finally:
        await pubsub.unsubscribe(channel)
        await pubsub.aclose()
        logger.debug("redis.pubsub.unsubscribed", channel=channel)


async def close() -> None:
    """Close the connection pool — call from app shutdown hook."""
    global _pool
    if _pool is not None:
        await _pool.aclose()
        _pool = None
