"""
API key auth — ensure protected endpoints enforce authentication.

These tests focus exclusively on the security layer:
- No API key → 401
- Valid API key → 200 (service is patched to return empty data)
- Wrong API key → 401

The service layer is patched to return empty results so no real DB
connection is attempted. Data correctness is tested in test_api_endpoints.py.
"""
from unittest.mock import AsyncMock, patch


def test_vessels_requires_api_key(client):
    resp = client.get("/api/v1/vessels/")
    assert resp.status_code == 401


def test_vessels_rejects_wrong_api_key(client):
    resp = client.get("/api/v1/vessels/", headers={"X-API-Key": "totally-wrong"})
    assert resp.status_code == 401


def test_vessels_accepts_valid_api_key(client, settings):
    """Valid API key reaches the handler — patch service so no DB is needed."""
    with patch(
        "app.api.v1.endpoints.vessels.vessel_service.get_latest_positions",
        new=AsyncMock(return_value=[]),
    ):
        resp = client.get("/api/v1/vessels/", headers={"X-API-Key": settings.api_key})
    assert resp.status_code == 200


def test_flights_requires_api_key(client):
    resp = client.get("/api/v1/flights/")
    assert resp.status_code == 401


def test_flights_rejects_wrong_api_key(client):
    resp = client.get("/api/v1/flights/", headers={"X-API-Key": "bad-key"})
    assert resp.status_code == 401


def test_flights_accepts_valid_api_key(client, settings):
    """Valid API key reaches the handler — patch service so no DB is needed."""
    with patch(
        "app.api.v1.endpoints.flights.flight_service.get_latest_positions",
        new=AsyncMock(return_value=[]),
    ):
        resp = client.get("/api/v1/flights/", headers={"X-API-Key": settings.api_key})
    assert resp.status_code == 200
