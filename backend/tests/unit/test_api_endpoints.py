"""
Unit tests for the API endpoints — vessels and flights.

We override the get_db dependency to return a mock session and patch the
service layer, so these tests exercise routing, auth, response shaping,
and error handling without any database connection.
"""
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.core.database import get_db
from app.core.config import get_settings
from app.schemas.vessel import VesselPositionOut, VesselListResponse
from app.schemas.flight import FlightPositionOut, FlightListResponse

settings = get_settings()
NOW = datetime.now(timezone.utc)

# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def api_headers():
    return {"X-API-Key": settings.api_key}


@pytest.fixture
def mock_db():
    """Override get_db so no real DB connection is needed."""
    db = AsyncMock()
    app.dependency_overrides[get_db] = lambda: db
    yield db
    app.dependency_overrides.pop(get_db, None)


def _make_vessel(**overrides):
    base = dict(
        mmsi="123456789", vessel_name="MV HORIZON", vessel_type="Cargo",
        latitude=1.26, longitude=103.82, speed=12.5, heading=45.0,
        course=45.0, status="underway", destination="SGSIN",
        source="mock", timestamp=NOW,
    )
    base.update(overrides)
    return VesselPositionOut(**base)


def _make_flight(**overrides):
    base = dict(
        icao24="abc123", callsign="TK1", origin_country="Turkey",
        latitude=41.0, longitude=28.5, altitude=10000.0,
        on_ground=False, velocity=250.0, heading=90.0,
        vertical_rate=0.0, source="opensky", timestamp=NOW,
    )
    base.update(overrides)
    return FlightPositionOut(**base)


# ── GET /api/v1/vessels/ ──────────────────────────────────────────────────────

class TestListVessels:
    def test_returns_vessels_list(self, mock_db, api_headers):
        vessels = [_make_vessel(mmsi="111"), _make_vessel(mmsi="222")]
        with patch(
            "app.api.v1.endpoints.vessels.vessel_service.get_latest_positions",
            new=AsyncMock(return_value=vessels),
        ):
            with TestClient(app) as client:
                resp = client.get("/api/v1/vessels/", headers=api_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 2
        assert body["vessels"][0]["mmsi"] == "111"

    def test_returns_empty_list_when_no_data(self, mock_db, api_headers):
        with patch(
            "app.api.v1.endpoints.vessels.vessel_service.get_latest_positions",
            new=AsyncMock(return_value=[]),
        ):
            with TestClient(app) as client:
                resp = client.get("/api/v1/vessels/", headers=api_headers)
        assert resp.status_code == 200
        assert resp.json()["count"] == 0

    def test_requires_auth(self, mock_db):
        with TestClient(app) as client:
            resp = client.get("/api/v1/vessels/")
        assert resp.status_code in (401, 403)

    def test_rejects_wrong_key(self, mock_db):
        with TestClient(app) as client:
            resp = client.get("/api/v1/vessels/", headers={"X-API-Key": "wrong"})
        assert resp.status_code in (401, 403)

    def test_limit_param_accepted(self, mock_db, api_headers):
        with patch(
            "app.api.v1.endpoints.vessels.vessel_service.get_latest_positions",
            new=AsyncMock(return_value=[]),
        ):
            with TestClient(app) as client:
                resp = client.get("/api/v1/vessels/?limit=10", headers=api_headers)
        assert resp.status_code == 200

    def test_limit_above_max_rejected(self, mock_db, api_headers):
        with TestClient(app) as client:
            resp = client.get("/api/v1/vessels/?limit=99999", headers=api_headers)
        assert resp.status_code == 422


# ── GET /api/v1/vessels/{mmsi} ────────────────────────────────────────────────

class TestGetVessel:
    def test_returns_vessel_detail(self, mock_db, api_headers):
        vessel = _make_vessel(mmsi="123456789")
        with patch(
            "app.api.v1.endpoints.vessels.vessel_service.get_vessel_latest",
            new=AsyncMock(return_value=vessel),
        ), patch(
            "app.api.v1.endpoints.vessels.vessel_service.get_vessel_track",
            new=AsyncMock(return_value=[]),
        ):
            with TestClient(app) as client:
                resp = client.get("/api/v1/vessels/123456789", headers=api_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["mmsi"] == "123456789"
        assert "latest" in body
        assert "track" in body

    def test_returns_404_when_not_found(self, mock_db, api_headers):
        with patch(
            "app.api.v1.endpoints.vessels.vessel_service.get_vessel_latest",
            new=AsyncMock(return_value=None),
        ):
            with TestClient(app) as client:
                resp = client.get("/api/v1/vessels/GHOST", headers=api_headers)
        assert resp.status_code == 404
        assert "GHOST" in resp.json()["detail"]

    def test_track_hours_param_accepted(self, mock_db, api_headers):
        vessel = _make_vessel()
        with patch(
            "app.api.v1.endpoints.vessels.vessel_service.get_vessel_latest",
            new=AsyncMock(return_value=vessel),
        ), patch(
            "app.api.v1.endpoints.vessels.vessel_service.get_vessel_track",
            new=AsyncMock(return_value=[]),
        ):
            with TestClient(app) as client:
                resp = client.get(
                    "/api/v1/vessels/123456789?track_hours=48", headers=api_headers
                )
        assert resp.status_code == 200


# ── GET /api/v1/flights/ ──────────────────────────────────────────────────────

class TestListFlights:
    def test_returns_flights_list(self, mock_db, api_headers):
        flights = [_make_flight(icao24="aaa"), _make_flight(icao24="bbb")]
        with patch(
            "app.api.v1.endpoints.flights.flight_service.get_latest_positions",
            new=AsyncMock(return_value=flights),
        ):
            with TestClient(app) as client:
                resp = client.get("/api/v1/flights/", headers=api_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 2
        assert body["flights"][0]["icao24"] == "aaa"

    def test_airborne_only_param_accepted(self, mock_db, api_headers):
        with patch(
            "app.api.v1.endpoints.flights.flight_service.get_latest_positions",
            new=AsyncMock(return_value=[]),
        ):
            with TestClient(app) as client:
                resp = client.get(
                    "/api/v1/flights/?airborne_only=true", headers=api_headers
                )
        assert resp.status_code == 200

    def test_requires_auth(self, mock_db):
        with TestClient(app) as client:
            resp = client.get("/api/v1/flights/")
        assert resp.status_code in (401, 403)

    def test_limit_above_max_rejected(self, mock_db, api_headers):
        with TestClient(app) as client:
            resp = client.get("/api/v1/flights/?limit=99999", headers=api_headers)
        assert resp.status_code == 422


# ── GET /api/v1/flights/{icao24} ──────────────────────────────────────────────

class TestGetFlight:
    def test_returns_flight(self, mock_db, api_headers):
        flight = _make_flight(icao24="abc123")
        with patch(
            "app.api.v1.endpoints.flights.flight_service.get_flight_latest",
            new=AsyncMock(return_value=flight),
        ):
            with TestClient(app) as client:
                resp = client.get("/api/v1/flights/abc123", headers=api_headers)
        assert resp.status_code == 200
        assert resp.json()["icao24"] == "abc123"

    def test_returns_404_when_not_found(self, mock_db, api_headers):
        with patch(
            "app.api.v1.endpoints.flights.flight_service.get_flight_latest",
            new=AsyncMock(return_value=None),
        ):
            with TestClient(app) as client:
                resp = client.get("/api/v1/flights/GHOST", headers=api_headers)
        assert resp.status_code == 404
