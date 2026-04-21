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


# ── POST /plan endpoint ───────────────────────────────────────────────────────

_PLAN_PAYLOAD = {
    "origin": "Shanghai",
    "destination": "Rotterdam",
    "priority": "high",
    "cargo_weight_tons": 10.0,
}

_PLAN_RESPONSE = {
    "origin": "Shanghai",
    "destination": "Rotterdam",
    "origin_coords": [121.47, 31.23],
    "destination_coords": [4.47, 51.92],
    "routes": [
        {
            "id": "air_express",
            "label": "Air Express",
            "mode": "air",
            "colour": "#c026d3",
            "waypoints": [[121.47, 31.23], [121.81, 31.14], [8.57, 50.03], [4.47, 51.92]],
            "distance_km": 9200,
            "eta_days": 1.0,
            "cost_usd": 18000,
            "risk_score": 0.02,
            "risk_level": "low",
            "risk_factors": [{"type": "nominal",
                              "description": "No significant threats",
                              "severity": 0.0}],
            "carriers": [{"name": "DHL Express", "price_usd": 20700,
                          "transit_days": 1.0, "notes": "IATA CEIV Pharma certified"}],
            "via": ["Hub-to-Hub Air Corridor"],
        },
    ],
    "generated_at": "2026-04-20T12:00:00+00:00",
    "data_sources": ["usgs", "gdelt"],
}


class TestRoutePlanEndpoint:
    def test_requires_api_key(self, client):
        resp = client.post("/api/v1/routes/plan", json=_PLAN_PAYLOAD)
        assert resp.status_code == 401

    def test_returns_200_with_mocked_planner(self, client):
        """
        plan_routes is imported locally inside the handler, so patch the
        source module attribute — Python re-evaluates the import on each call
        but resolves against the (now-patched) module object.
        """
        from unittest.mock import patch, AsyncMock
        from app.schemas.route_plan import (
            RoutePlanResponse, PlannedRoute, RouteMode, RouteRiskFactor, CarrierQuote,
        )
        fake_route = PlannedRoute(
            id="air_express", label="Air Express", mode=RouteMode.air,
            colour="#c026d3",
            waypoints=[[121.47, 31.23], [4.47, 51.92]],
            distance_km=9200, eta_days=1.0, cost_usd=18000,
            risk_score=0.02, risk_level="low",
            risk_factors=[RouteRiskFactor(type="nominal",
                                          description="No threats", severity=0.0)],
            carriers=[CarrierQuote(name="DHL Express", price_usd=20700,
                                   transit_days=1.0, notes=None)],
            via=["Hub-to-Hub"],
        )
        fake_response = RoutePlanResponse(
            origin="Shanghai", destination="Rotterdam",
            origin_coords=[121.47, 31.23],
            destination_coords=[4.47, 51.92],
            routes=[fake_route],
            generated_at="2026-04-20T12:00:00+00:00",
            data_sources=["gdelt"],
        )
        mock_plan = AsyncMock(return_value=fake_response)
        with patch("app.services.route_planner.plan_routes", mock_plan):
            resp = client.post(
                "/api/v1/routes/plan",
                json=_PLAN_PAYLOAD,
                headers=HEADERS,
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["origin"] == "Shanghai"
        assert len(body["routes"]) >= 1

    def test_rejects_missing_origin(self, client):
        payload = {**_PLAN_PAYLOAD}
        del payload["origin"]
        resp = client.post("/api/v1/routes/plan", json=payload, headers=HEADERS)
        assert resp.status_code == 422

    def test_rejects_missing_destination(self, client):
        payload = {**_PLAN_PAYLOAD}
        del payload["destination"]
        resp = client.post("/api/v1/routes/plan", json=payload, headers=HEADERS)
        assert resp.status_code == 422

    def test_rejects_invalid_priority(self, client):
        payload = {**_PLAN_PAYLOAD, "priority": "ultra"}
        resp = client.post("/api/v1/routes/plan", json=payload, headers=HEADERS)
        assert resp.status_code == 422

    def test_rejects_negative_weight(self, client):
        payload = {**_PLAN_PAYLOAD, "cargo_weight_tons": -5.0}
        resp = client.post("/api/v1/routes/plan", json=payload, headers=HEADERS)
        assert resp.status_code == 422

    def test_accepts_all_priority_values(self, client):
        from unittest.mock import patch, AsyncMock
        mock_plan = AsyncMock(return_value=_PLAN_RESPONSE)
        for priority in ("high", "medium", "low"):
            with patch("app.services.route_planner.plan_routes", mock_plan):
                resp = client.post(
                    "/api/v1/routes/plan",
                    json={**_PLAN_PAYLOAD, "priority": priority},
                    headers=HEADERS,
                )
            # 422 would mean schema rejection — that's a test failure
            assert resp.status_code != 422, f"priority={priority!r} rejected by schema"
