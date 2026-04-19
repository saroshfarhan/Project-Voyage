import asyncio
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.logging import logger, setup_logging
from app.core import redis as redis_client
from app.api.v1.router import api_router

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):  # type: ignore[type-arg]
    setup_logging(debug=settings.debug)
    logger.info("voyage.startup", version=settings.app_version)
    yield
    # Clean up the shared Redis connection pool on shutdown
    await redis_client.close()
    logger.info("voyage.shutdown")


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix="/api/v1")


@app.get("/health", tags=["system"])
async def health() -> dict[str, Any]:
    return {"status": "ok", "version": settings.app_version}


@app.get("/ready", tags=["system"])
async def readiness() -> dict[str, Any]:
    """K8s readiness probe — add DB/Redis checks here later."""
    return {"status": "ready"}


# ── WebSocket — live position stream ─────────────────────────────────────────
#
# Architecture:
#   Browser connects → handler subscribes to Redis channel `voyage:live:positions`
#   Kafka consumers publish to that channel whenever they flush a batch to DB
#   Redis fan-outs the message to every subscribed WebSocket handler
#   Each handler forwards it to its connected browser
#
# Why Redis pub/sub (not a shared in-process list)?
#   The API runs with multiple uvicorn workers (or multiple K8s pods).
#   An in-process list only sees connections on the current process.
#   Redis is the shared bus that makes all replicas work together.
#
# Filter support:
#   The client can send a JSON filter message: {"type": "vessel"|"flight"|"all"}
#   The handler stores it and skips non-matching messages going forward.

async def _send_positions(ws: WebSocket, filter_type: str = "all") -> None:
    """Subscribe to Redis and forward matching position messages to the browser."""
    async for message in redis_client.subscribe_and_yield(redis_client.CHANNEL_POSITIONS):
        msg_type = message.get("type", "all")
        if filter_type != "all" and msg_type != filter_type:
            continue
        await ws.send_json(message)


async def _receive_filters(ws: WebSocket, state: dict[str, Any]) -> None:
    """Listen for filter commands from the browser and update shared state."""
    while True:
        try:
            data = await ws.receive_json()
            if isinstance(data, dict) and "type" in data:
                state["filter"] = data["type"]
                logger.debug("ws.filter_set", filter=data["type"])
        except Exception:
            break


@app.websocket("/ws/live")
async def websocket_live(ws: WebSocket) -> None:
    """
    Streams real-time vessel + flight positions to the browser.

    Send {"type": "vessel"} or {"type": "flight"} to filter.
    Send {"type": "all"} to restore both streams.
    """
    await ws.accept()
    logger.info("ws.connected")

    # Shared mutable state between the two concurrent tasks
    state: dict[str, Any] = {"filter": "all"}

    # Run sender + receiver concurrently — cancel both when either ends
    sender = asyncio.create_task(_send_positions(ws, state["filter"]))
    receiver = asyncio.create_task(_receive_filters(ws, state))

    try:
        done, pending = await asyncio.wait(
            [sender, receiver],
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
    except WebSocketDisconnect:
        sender.cancel()
        receiver.cancel()
    finally:
        logger.info("ws.disconnected")
