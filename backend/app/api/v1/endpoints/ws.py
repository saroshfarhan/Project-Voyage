"""
WebSocket endpoint — real-time vessel + flight position streaming.

Architecture:
  1. Browser connects to ws://localhost:8000/ws/live
  2. This handler subscribes to Redis pub/sub channel voyage:live:positions
  3. The vessel/flight Kafka consumers publish to that channel on every DB flush
  4. We relay each message to the connected browser as JSON

Redis pub/sub means all FastAPI replicas broadcast to all clients — the
in-memory channel is shared across the whole fleet via Redis.

Optional filter:
  ?types=vessel,flight   — only receive the listed entity types
  ?types=vessel          — vessels only
  (default: all types)
"""
from __future__ import annotations

import asyncio
from typing import Any

import structlog
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.core.redis import CHANNEL_POSITIONS, subscribe_and_yield

logger = structlog.get_logger()
router = APIRouter()


@router.websocket("/live")
async def ws_live(
    websocket: WebSocket,
    types: str | None = Query(
        default=None,
        description="Comma-separated entity types to receive: vessel, flight. Default: all.",
    ),
) -> None:
    """
    Stream real-time vessel and flight positions to the browser.

    Each message is a JSON object with at least:
      {"type": "vessel"|"flight", "lat": float, "lon": float, ...}

    The optional `types` query param acts as a client-side filter so mobile
    clients can reduce bandwidth by requesting only vessel data, for example.
    """
    await websocket.accept()

    # Parse optional filter
    allowed_types: set[str] | None = None
    if types:
        allowed_types = {t.strip().lower() for t in types.split(",") if t.strip()}

    client = websocket.client
    logger.info("ws.connected", client=str(client), filter=allowed_types)

    try:
        async for message in subscribe_and_yield(CHANNEL_POSITIONS):
            # Apply client filter if requested
            if allowed_types and message.get("type") not in allowed_types:
                continue
            try:
                await websocket.send_json(message)
            except WebSocketDisconnect:
                break
            except Exception as exc:
                logger.warning("ws.send_error", error=str(exc))
                break
    except asyncio.CancelledError:
        pass
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("ws.error", error=str(exc))
    finally:
        logger.info("ws.disconnected", client=str(client))
