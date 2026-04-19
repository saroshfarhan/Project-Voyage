"""
Tests for GET /api/v1/routes/risk and /api/v1/routes/eta.

Pattern: mock the httpx call to the ML service so we don't need
the ML container running during unit tests.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

# ── Helpers ───────────────────────────────────────────────────────────────────

_RISK_RESPONSE = {
    "risk_score": 0.65,
    "risk_level": "high",
    "confidence": 0.8,
    "factors": [{"type": "conflict", "description": "Armed conflict", "severity": 0.8,
                 "contribution": 0.6, "latitude": 15.0, "longitude": 42.0, "source": "hapi"}],
    "waypoints_scored": 10,
    "route_length_km": 1847.0,
    "events_found": 3,
    "recommendation": "HIGH RISK: Consider alternate routing.",
    "scored_at": "2026-04-19T10:00:00+00:00",
}

_ETA_RESPONSE = {
    "distance_km": 5820.0,
    "speed_knots": 15.0,
    "estimated_hours": 211.3,
    "estimated_hours_min": 179.6,
    "estimated_hours_max": 243.0,
    "weather_penalty_pct": 10.0,
    "vessel_type_used": "container",
}

HEADERS = {"X-API-Key": "changeme"}


def _mock_ml_response(data: dict, status: int = 200):
    """Return a mock httpx.Response."""
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status
    resp.json.return_value = data
    resp.raise_for_status = MagicMock()
    if status >= 400:
        resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            "error", request=MagicMock(), response=resp
        )
    return resp


# ── Risk endpoint ─────────────────────────────────────────────────────────────

class TestRouteRiskEndpoint:
    def test_returns_risk_score_from_ml_service(self, client):
        mock_client = AsyncMock()
        mock_client.is_closed = False
        mock_client.post = AsyncMock(return_value=_mock_ml_response(_RISK_RESPONSE))

        with patch("app.api.v1.endpoints.routes._get_ml_client", return_value=mock_client):
            resp = client.get(
                "/api/v1/routes/risk",
                params={"origin_lat": 1.29, "origin_lon": 103.85,
                        "dest_lat": 25.20, "dest_lon": 55.27},
                headers=HEADERS,
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["risk_score"] == 0.65
        assert body["risk_level"] == "high"

    def test_requires_api_key(self, client):
        resp = client.get(
            "/api/v1/routes/risk",
            params={"origin_lat": 1.29, "origin_lon": 103.85,
                    "dest_lat": 25.20, "dest_lon": 55.27},
        )
        assert resp.status_code == 401

    def test_degraded_response_when_ml_unavailable(self, client):
        """When ML service is unreachable, return a degraded stub — not a 500."""
        mock_client = AsyncMock()
        mock_client.is_closed = False
        mock_client.post = AsyncMock(
            side_effect=httpx.ConnectError("Connection refused")
        )

        with patch("app.api.v1.endpoints.routes._get_ml_client", return_value=mock_client):
            resp = client.get(
                "/api/v1/routes/risk",
                params={"origin_lat": 1.29, "origin_lon": 103.85,
                        "dest_lat": 25.20, "dest_lon": 55.27},
                headers=HEADERS,
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["risk_score"] is None
        assert body["risk_level"] == "unknown"
        assert "unavailable" in body["note"].lower()

    def test_502_when_ml_returns_error_status(self, client):
        mock_client = AsyncMock()
        mock_client.is_closed = False
        mock_client.post = AsyncMock(
            return_value=_mock_ml_response({}, status=500)
        )

        with patch("app.api.v1.endpoints.routes._get_ml_client", return_value=mock_client):
            resp = client.get(
                "/api/v1/routes/risk",
                params={"origin_lat": 1.29, "origin_lon": 103.85,
                        "dest_lat": 25.20, "dest_lon": 55.27},
                headers=HEADERS,
            )

        assert resp.status_code == 502

    def test_passes_waypoints_param_to_ml(self, client):
        mock_client = AsyncMock()
        mock_client.is_closed = False
        mock_client.post = AsyncMock(return_value=_mock_ml_response(_RISK_RESPONSE))

        with patch("app.api.v1.endpoints.routes._get_ml_client", return_value=mock_client):
            client.get(
                "/api/v1/routes/risk",
                params={"origin_lat": 1.29, "origin_lon": 103.85,
                        "dest_lat": 25.20, "dest_lon": 55.27,
                        "waypoints": 15},
                headers=HEADERS,
            )

        call_json = mock_client.post.call_args[1]["json"]
        assert call_json["waypoints"] == 15


# ── ETA endpoint ──────────────────────────────────────────────────────────────

class TestRouteETAEndpoint:
    def test_returns_eta_from_ml_service(self, client):
        mock_client = AsyncMock()
        mock_client.is_closed = False
        mock_client.post = AsyncMock(return_value=_mock_ml_response(_ETA_RESPONSE))

        with patch("app.api.v1.endpoints.routes._get_ml_client", return_value=mock_client):
            resp = client.get(
                "/api/v1/routes/eta",
                params={"origin_lat": 1.29, "origin_lon": 103.85,
                        "dest_lat": 25.20, "dest_lon": 55.27,
                        "vessel_type": "container"},
                headers=HEADERS,
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["estimated_hours"] == pytest.approx(211.3)
        assert body["vessel_type_used"] == "container"

    def test_requires_api_key(self, client):
        resp = client.get(
            "/api/v1/routes/eta",
            params={"origin_lat": 1.29, "origin_lon": 103.85,
                    "dest_lat": 25.20, "dest_lon": 55.27},
        )
        assert resp.status_code == 401

    def test_degraded_when_ml_unavailable(self, client):
        mock_client = AsyncMock()
        mock_client.is_closed = False
        mock_client.post = AsyncMock(
            side_effect=httpx.TimeoutException("timeout")
        )

        with patch("app.api.v1.endpoints.routes._get_ml_client", return_value=mock_client):
            resp = client.get(
                "/api/v1/routes/eta",
                params={"origin_lat": 1.29, "origin_lon": 103.85,
                        "dest_lat": 25.20, "dest_lon": 55.27},
                headers=HEADERS,
            )

        assert resp.status_code == 200
        assert resp.json()["estimated_hours"] is None
