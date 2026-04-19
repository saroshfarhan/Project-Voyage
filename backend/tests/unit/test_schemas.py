"""
Unit tests for Pydantic schemas — validation, coercion, rejection.

No DB, no network. These tests verify that the schema layer
correctly accepts good data and rejects bad data before it ever
hits the database or goes out to the API consumer.
"""
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.schemas.vessel import VesselPositionIn, VesselPositionOut, VesselListResponse
from app.schemas.flight import FlightPositionIn, FlightPositionOut, FlightListResponse

NOW = datetime.now(timezone.utc)


# ── VesselPositionIn ──────────────────────────────────────────────────────────

class TestVesselPositionIn:
    def test_valid_minimal(self):
        v = VesselPositionIn(
            timestamp=NOW,
            mmsi="123456789",
            latitude=1.26,
            longitude=103.82,
        )
        assert v.mmsi == "123456789"
        assert v.source == "aishub"   # default applied

    def test_valid_full(self):
        v = VesselPositionIn(
            timestamp=NOW,
            mmsi="987654321",
            vessel_name="MV TEST",
            vessel_type="Cargo",
            latitude=25.10,
            longitude=55.14,
            speed=8.0,
            heading=270.0,
            course=270.0,
            status="underway",
            destination="AEDXB",
            draught=12.5,
            source="aishub",
        )
        assert v.vessel_name == "MV TEST"
        assert v.speed == 8.0

    def test_latitude_out_of_range_rejected(self):
        with pytest.raises(ValidationError) as exc_info:
            VesselPositionIn(timestamp=NOW, mmsi="123", latitude=91.0, longitude=0.0)
        assert "latitude" in str(exc_info.value)

    def test_longitude_out_of_range_rejected(self):
        with pytest.raises(ValidationError):
            VesselPositionIn(timestamp=NOW, mmsi="123", latitude=0.0, longitude=181.0)

    def test_empty_mmsi_rejected(self):
        with pytest.raises(ValidationError):
            VesselPositionIn(timestamp=NOW, mmsi="", latitude=0.0, longitude=0.0)

    def test_optional_fields_default_to_none(self):
        v = VesselPositionIn(timestamp=NOW, mmsi="123", latitude=0.0, longitude=0.0)
        assert v.vessel_name is None
        assert v.speed is None
        assert v.heading is None


# ── VesselPositionOut ─────────────────────────────────────────────────────────

class TestVesselPositionOut:
    def _make(self, **overrides):
        base = dict(
            mmsi="123456789",
            vessel_name="MV HORIZON",
            vessel_type="Cargo",
            latitude=1.26,
            longitude=103.82,
            speed=12.5,
            heading=45.0,
            course=45.0,
            status="underway",
            destination="SGSIN",
            source="mock",
            timestamp=NOW,
        )
        base.update(overrides)
        return VesselPositionOut(**base)

    def test_creates_correctly(self):
        v = self._make()
        assert v.mmsi == "123456789"
        assert v.source == "mock"

    def test_nullable_fields_accepted(self):
        v = self._make(vessel_name=None, speed=None, heading=None)
        assert v.vessel_name is None


# ── VesselListResponse ────────────────────────────────────────────────────────

class TestVesselListResponse:
    def test_empty_list(self):
        r = VesselListResponse(vessels=[], count=0, as_of=NOW)
        assert r.count == 0
        assert r.vessels == []

    def test_count_reflects_list(self):
        pos = VesselPositionOut(
            mmsi="1", vessel_name=None, vessel_type=None,
            latitude=0.0, longitude=0.0, speed=None, heading=None,
            course=None, status=None, destination=None,
            source="mock", timestamp=NOW,
        )
        r = VesselListResponse(vessels=[pos], count=1, as_of=NOW)
        assert r.count == 1
        assert len(r.vessels) == 1


# ── FlightPositionIn ──────────────────────────────────────────────────────────

class TestFlightPositionIn:
    def test_valid_minimal(self):
        f = FlightPositionIn(timestamp=NOW, icao24="abc123")
        assert f.icao24 == "abc123"
        assert f.on_ground is False       # default
        assert f.source == "opensky"      # default

    def test_on_ground_defaults_false(self):
        f = FlightPositionIn(timestamp=NOW, icao24="abc123")
        assert f.on_ground is False

    def test_latitude_out_of_range_rejected(self):
        with pytest.raises(ValidationError):
            FlightPositionIn(timestamp=NOW, icao24="abc123", latitude=95.0, longitude=0.0)

    def test_empty_icao24_rejected(self):
        with pytest.raises(ValidationError):
            FlightPositionIn(timestamp=NOW, icao24="")

    def test_optional_coords_accepted(self):
        # OpenSky sometimes returns nulls for position
        f = FlightPositionIn(timestamp=NOW, icao24="abc123", latitude=None, longitude=None)
        assert f.latitude is None


# ── FlightListResponse ────────────────────────────────────────────────────────

class TestFlightListResponse:
    def test_empty_list(self):
        r = FlightListResponse(flights=[], count=0, as_of=NOW)
        assert r.count == 0

    def test_with_one_flight(self):
        pos = FlightPositionOut(
            icao24="abc", callsign="TK1", origin_country="TR",
            latitude=41.0, longitude=28.0, altitude=10000.0,
            on_ground=False, velocity=250.0, heading=90.0,
            vertical_rate=0.0, source="opensky", timestamp=NOW,
        )
        r = FlightListResponse(flights=[pos], count=1, as_of=NOW)
        assert r.flights[0].icao24 == "abc"
