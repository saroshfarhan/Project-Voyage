"""
Unit tests for ingestion worker normalisation logic — no network calls.

Covers the _normalize() methods which transform raw API/WebSocket payloads
into our internal schema dicts. No Kafka, no DB, no external connections.
"""
import pytest
from datetime import datetime, timezone

from ingestion.ais.aisstream_worker import AISStreamWorker
from ingestion.flights.opensky_worker import OpenSkyWorker


# ── AISStreamWorker._normalize ────────────────────────────────────────────────

class TestAISStreamNormalize:
    def _worker(self):
        return AISStreamWorker()

    def _valid_msg(self, **overrides):
        """Build a minimal valid AISstream PositionReport message."""
        base = {
            "MessageType": "PositionReport",
            "MetaData": {
                "MMSI": 123456789,
                "ShipName": "MV HORIZON",
                "latitude": 1.26,
                "longitude": 103.82,
                "time_utc": "2024-06-01 10:30:00 +0000 UTC",
            },
            "Message": {
                "PositionReport": {
                    "Latitude": 1.26,
                    "Longitude": 103.82,
                    "Sog": 12.5,
                    "TrueHeading": 45,
                    "Cog": 45.0,
                    "NavigationalStatus": 0,
                }
            },
        }
        base.update(overrides)
        return base

    def test_normalize_valid_message(self):
        w = self._worker()
        result = w._normalize(self._valid_msg())
        assert result is not None
        assert result["mmsi"] == "123456789"
        assert result["vessel_name"] == "MV HORIZON"
        assert result["latitude"] == 1.26
        assert result["longitude"] == 103.82
        assert result["speed"] == 12.5
        assert result["heading"] == 45.0
        assert result["status"] == "underway"   # NavigationalStatus 0
        assert result["source"] == "aisstream"

    def test_normalize_returns_none_for_wrong_message_type(self):
        w = self._worker()
        msg = self._valid_msg()
        msg["MessageType"] = "StaticReport"
        assert w._normalize(msg) is None

    def test_normalize_returns_none_for_zero_mmsi(self):
        w = self._worker()
        msg = self._valid_msg()
        msg["MetaData"]["MMSI"] = 0
        assert w._normalize(msg) is None

    def test_normalize_returns_none_for_missing_lat_lon(self):
        w = self._worker()
        msg = self._valid_msg()
        msg["Message"]["PositionReport"].pop("Latitude")
        msg["Message"]["PositionReport"].pop("Longitude")
        msg["MetaData"].pop("latitude")
        msg["MetaData"].pop("longitude")
        assert w._normalize(msg) is None

    def test_normalize_trims_vessel_name_whitespace(self):
        w = self._worker()
        msg = self._valid_msg()
        msg["MetaData"]["ShipName"] = "  PADDED NAME   "
        result = w._normalize(msg)
        assert result["vessel_name"] == "PADDED NAME"

    def test_normalize_heading_511_becomes_none(self):
        """TrueHeading 511 means 'not available' in AIS spec."""
        w = self._worker()
        msg = self._valid_msg()
        msg["Message"]["PositionReport"]["TrueHeading"] = 511
        result = w._normalize(msg)
        assert result["heading"] is None

    def test_normalize_cog_360_becomes_none(self):
        """CoG 360.0 means 'not available' in AIS spec."""
        w = self._worker()
        msg = self._valid_msg()
        msg["Message"]["PositionReport"]["Cog"] = 360.0
        result = w._normalize(msg)
        assert result["course"] is None

    def test_normalize_falls_back_to_metadata_lat_lon(self):
        """When inner PositionReport has no lat/lon, use MetaData fallback."""
        w = self._worker()
        msg = self._valid_msg()
        msg["Message"]["PositionReport"].pop("Latitude")
        msg["Message"]["PositionReport"].pop("Longitude")
        # MetaData still has latitude / longitude
        result = w._normalize(msg)
        assert result is not None
        assert result["latitude"] == pytest.approx(1.26)

    def test_normalize_bad_timestamp_falls_back_to_now(self):
        w = self._worker()
        msg = self._valid_msg()
        msg["MetaData"]["time_utc"] = "not-a-date"
        result = w._normalize(msg)
        assert result is not None
        # Timestamp should be an ISO string in the last few seconds
        ts = datetime.fromisoformat(result["timestamp"])
        assert ts.tzinfo is not None

    def test_normalize_maps_nav_status_at_anchor(self):
        w = self._worker()
        msg = self._valid_msg()
        msg["Message"]["PositionReport"]["NavigationalStatus"] = 1
        result = w._normalize(msg)
        assert result["status"] == "at_anchor"

    def test_normalize_unknown_nav_status_is_none(self):
        w = self._worker()
        msg = self._valid_msg()
        msg["Message"]["PositionReport"]["NavigationalStatus"] = 15  # default "not defined"
        result = w._normalize(msg)
        assert result["status"] is None


# ── OpenSkyWorker._normalize ──────────────────────────────────────────────────

class TestOpenSkyNormalize:
    def _worker(self):
        return OpenSkyWorker()

    def _valid_state(self):
        """Build a minimal valid OpenSky state vector (17 elements)."""
        return [
            "abc123",      # [0]  icao24
            "TK1234  ",    # [1]  callsign (trailing spaces are common)
            "Turkey",      # [2]  origin_country
            None,          # [3]  time_position
            None,          # [4]  last_contact
            28.5,          # [5]  longitude
            41.0,          # [6]  latitude
            9000.0,        # [7]  baro_altitude
            False,         # [8]  on_ground
            250.0,         # [9]  velocity m/s
            180.0,         # [10] heading
            -2.0,          # [11] vertical_rate
            None,          # [12] sensors
            9100.0,        # [13] geo_altitude
            None,          # [14]
            None,          # [15]
            None,          # [16]
        ]

    def test_normalize_state_vector(self):
        w = self._worker()
        result = w._normalize(self._valid_state())
        assert result["icao24"] == "abc123"
        assert result["callsign"] == "TK1234"  # trailing spaces stripped
        assert result["latitude"] == 41.0
        assert result["longitude"] == 28.5
        assert result["on_ground"] is False
        assert result["source"] == "opensky"

    def test_normalize_strips_callsign_whitespace(self):
        w = self._worker()
        state = self._valid_state()
        state[1] = "  BA007  "
        result = w._normalize(state)
        assert result["callsign"] == "BA007"

    def test_normalize_none_callsign_becomes_none(self):
        w = self._worker()
        state = self._valid_state()
        state[1] = None
        result = w._normalize(state)
        assert result["callsign"] is None

    def test_normalize_on_ground_true(self):
        w = self._worker()
        state = self._valid_state()
        state[8] = True
        result = w._normalize(state)
        assert result["on_ground"] is True


# ── OpenSkyWorker.fetch — rate-limit handling ─────────────────────────────────

import httpx
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestOpenSkyFetch:
    """Verify fetch() gracefully handles errors without raising or retrying."""

    @pytest.mark.asyncio
    async def test_returns_empty_list_on_429(self):
        """
        When OpenSky returns 429 we should get [] back, NOT an exception.
        The next scheduled hourly cron run will retry naturally.
        """
        mock_resp = MagicMock()
        mock_resp.status_code = 429
        mock_resp.headers = {"Retry-After": "60"}
        mock_resp.request = MagicMock()

        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_resp)

        with patch("ingestion.flights.opensky_worker.httpx.AsyncClient", return_value=mock_client):
            worker = OpenSkyWorker()
            result = await worker.fetch()

        assert result == []

    @pytest.mark.asyncio
    async def test_returns_empty_list_on_network_error(self):
        """Network errors (timeout, refused) return [] without raising."""
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(side_effect=httpx.ConnectError("Connection refused"))

        with patch("ingestion.flights.opensky_worker.httpx.AsyncClient", return_value=mock_client):
            worker = OpenSkyWorker()
            result = await worker.fetch()

        assert result == []

    @pytest.mark.asyncio
    async def test_returns_empty_list_on_5xx(self):
        """Server errors return [] without raising."""
        mock_resp = MagicMock()
        mock_resp.status_code = 503
        mock_resp.is_success = False
        mock_resp.headers = {}

        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_resp)

        with patch("ingestion.flights.opensky_worker.httpx.AsyncClient", return_value=mock_client):
            worker = OpenSkyWorker()
            result = await worker.fetch()

        assert result == []

    @pytest.mark.asyncio
    async def test_returns_records_on_200(self):
        """Happy path: 200 response with two state vectors returns two records."""
        states = [
            ["aa1111", "BA001", "UK", None, None, -0.1, 51.5, 9000.0, False,
             200.0, 90.0, 0.0, None, 9100.0, None, None, None],
            ["bb2222", "AF002", "France", None, None, 2.3, 48.9, 11000.0, False,
             220.0, 180.0, 0.0, None, 11100.0, None, None, None],
        ]
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.is_success = True
        mock_resp.json.return_value = {"states": states}

        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_resp)

        with patch("ingestion.flights.opensky_worker.httpx.AsyncClient", return_value=mock_client):
            worker = OpenSkyWorker()
            result = await worker.fetch()

        assert len(result) == 2
        assert result[0]["icao24"] == "aa1111"
        assert result[1]["callsign"] == "AF002"
