from fastapi import APIRouter

from app.api.v1.endpoints import vessels, flights, routes, health, ws

api_router = APIRouter()

api_router.include_router(health.router, prefix="/health", tags=["health"])
api_router.include_router(vessels.router, prefix="/vessels", tags=["vessels"])
api_router.include_router(flights.router, prefix="/flights", tags=["flights"])
api_router.include_router(routes.router, prefix="/routes", tags=["routes"])
api_router.include_router(ws.router, prefix="/ws", tags=["websocket"])
