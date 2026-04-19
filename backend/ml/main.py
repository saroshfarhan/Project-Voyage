"""
ML Microservice — Project Voyage

A lightweight FastAPI service that scores route risk and estimates ETAs using
live data from TimescaleDB and logs predictions to MLflow.

Endpoints:
  POST /predict/route-risk   — geopolitical + weather risk score (0–1)
  POST /predict/eta          — haversine ETA with weather penalty
  GET  /health               — liveness probe

Why a separate service (ADR-007)?
  ML dependencies (mlflow, scikit-learn, numpy) are heavy and have a different
  update cycle than the main API. Isolating them means:
    - Main API image stays lean
    - ML models can be updated without an API rollout
    - Different CPU/memory scaling profile in production
"""
import os
import sys

import mlflow
import structlog
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# Ensure `backend/` is on the path so shared `app.core.*` modules are importable
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import get_settings
from app.core.logging import setup_logging
from ml.routers import risk, eta

settings = get_settings()
setup_logging(debug=settings.debug)
logger = structlog.get_logger()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Project Voyage — ML Service",
        description="Route risk scoring and ETA forecasting for maritime logistics.",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    # ── MLflow setup ──────────────────────────────────────────────────────────
    mlflow_uri = os.getenv("MLFLOW_TRACKING_URI", "http://mlflow:5000")
    mlflow.set_tracking_uri(mlflow_uri)
    logger.info("mlflow.configured", uri=mlflow_uri)

    # ── Routers ───────────────────────────────────────────────────────────────
    app.include_router(risk.router,  prefix="/predict", tags=["risk"])
    app.include_router(eta.router,   prefix="/predict", tags=["eta"])

    # ── Health ────────────────────────────────────────────────────────────────
    @app.get("/health", tags=["health"])
    async def health() -> dict:
        return {"status": "ok", "service": "ml-service", "version": "0.1.0"}

    @app.on_event("startup")
    async def on_startup() -> None:
        logger.info("ml_service.started")

    @app.on_event("shutdown")
    async def on_shutdown() -> None:
        logger.info("ml_service.stopped")

    return app


app = create_app()

if __name__ == "__main__":
    uvicorn.run(
        "ml.main:app",
        host="0.0.0.0",
        port=8001,
        reload=settings.debug,
    )
