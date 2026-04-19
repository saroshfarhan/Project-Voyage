"""Sanity checks — API boots, health endpoints respond correctly."""
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, patch

from app.core import redis as redis_module


def test_health_returns_ok(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "version" in body


def test_readiness_returns_ready(client):
    resp = client.get("/ready")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ready"


def test_docs_are_available(client):
    resp = client.get("/docs")
    assert resp.status_code == 200


def test_openapi_schema_is_valid(client):
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    schema = resp.json()
    assert schema["info"]["title"] == "Project Voyage API"
    assert "/api/v1/vessels/" in schema["paths"]
    assert "/api/v1/flights/" in schema["paths"]


# ── /health/freshness ─────────────────────────────────────────────────────────

def test_freshness_returns_all_sources(client):
    """Response includes an entry for every tracked source."""
    recent = datetime.now(timezone.utc).isoformat()
    fetches = {s: recent for s in ["opensky", "openmeteo", "gdelt", "hapi", "aisstream"]}

    with patch.object(redis_module, "get_redis") as mock_get:
        mock_redis = AsyncMock()
        mock_redis.mget = AsyncMock(return_value=list(fetches.values()))
        mock_get.return_value = mock_redis
        resp = client.get("/api/v1/health/freshness")

    assert resp.status_code == 200
    body = resp.json()
    assert "sources" in body
    assert "checked_at" in body
    for source in ["opensky", "openmeteo", "gdelt", "hapi", "aisstream"]:
        assert source in body["sources"]


def test_freshness_status_ok_for_recent_fetch(client):
    """Fetched < 2 hours ago → status 'ok'."""
    recent = datetime.now(timezone.utc).isoformat()

    with patch.object(redis_module, "get_redis") as mock_get:
        mock_redis = AsyncMock()
        mock_redis.mget = AsyncMock(return_value=[recent, recent, recent, recent, recent])
        mock_get.return_value = mock_redis
        resp = client.get("/api/v1/health/freshness")

    body = resp.json()
    assert body["sources"]["opensky"]["status"] == "ok"
    assert body["sources"]["opensky"]["age_seconds"] is not None
    assert body["sources"]["opensky"]["age_seconds"] < 5  # just fetched


def test_freshness_status_stale_for_old_fetch(client):
    """Fetched 3 hours ago → status 'stale'."""
    old = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()

    with patch.object(redis_module, "get_redis") as mock_get:
        mock_redis = AsyncMock()
        mock_redis.mget = AsyncMock(return_value=[old, old, old, old, old])
        mock_get.return_value = mock_redis
        resp = client.get("/api/v1/health/freshness")

    body = resp.json()
    assert body["sources"]["opensky"]["status"] == "stale"


def test_freshness_status_unknown_when_never_fetched(client):
    """Source that has never fetched returns null last_fetch and 'unknown' status."""
    with patch.object(redis_module, "get_redis") as mock_get:
        mock_redis = AsyncMock()
        mock_redis.mget = AsyncMock(return_value=[None, None, None, None, None])
        mock_get.return_value = mock_redis
        resp = client.get("/api/v1/health/freshness")

    body = resp.json()
    assert body["sources"]["opensky"]["last_fetch"] is None
    assert body["sources"]["opensky"]["status"] == "unknown"
