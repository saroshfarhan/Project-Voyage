"""
Unit tests for the service layer — vessel_service and flight_service.

The service functions talk to the database via SQLAlchemy AsyncSession.
We mock the session so these tests run fast without any DB connection.

Pattern:
  1. Create a mock session with AsyncMock
  2. Configure mock.execute().fetchall() / .fetchone() to return fake rows
  3. Assert the service returns correctly-shaped Pydantic objects

pytestmark ensures all async test methods in classes are run as asyncio
coroutines regardless of pytest-asyncio version.
"""
import pytest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

from app.services import vessel_service, flight_service
from app.services.flight_service import bulk_upsert_flight_positions

pytestmark = pytest.mark.asyncio

NOW = datetime.now(timezone.utc)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_mapping(**kwargs):
    """Return a MagicMock that behaves like a SQLAlchemy Row mapping."""
    m = MagicMock()
    m._mapping = kwargs
    return m


def _mock_session_with_rows(rows):
    """Return an AsyncMock session whose execute() returns the given rows."""
    result = MagicMock()
    result.fetchall.return_value = rows
    result.fetchone.return_value = rows[0] if rows else None

    session = AsyncMock()
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()
    return session


# ── vessel_service ────────────────────────────────────────────────────────────

class TestGetLatestVesselPositions:
    async def test_returns_empty_list_when_no_rows(self):
        db = _mock_session_with_rows([])
        result = await vessel_service.get_latest_positions(db)
        assert result == []

    async def test_returns_one_position(self):
        row = _make_mapping(
            id=1, timestamp=NOW, mmsi="123456789",
            vessel_name="MV HORIZON", vessel_type="Cargo",
            latitude=1.26, longitude=103.82, speed=12.5,
            heading=45.0, course=45.0, status="underway",
            destination="SGSIN", source="mock",
        )
        db = _mock_session_with_rows([row])
        result = await vessel_service.get_latest_positions(db)
        assert len(result) == 1
        assert result[0].mmsi == "123456789"
        assert result[0].latitude == 1.26

    async def test_returns_multiple_positions(self):
        rows = [
            _make_mapping(
                id=i, timestamp=NOW, mmsi=str(i),
                vessel_name=f"V{i}", vessel_type=None,
                latitude=float(i), longitude=float(i),
                speed=None, heading=None, course=None,
                status=None, destination=None, source="mock",
            )
            for i in range(1, 4)
        ]
        db = _mock_session_with_rows(rows)
        result = await vessel_service.get_latest_positions(db, limit=10)
        assert len(result) == 3
        assert result[1].mmsi == "2"

    async def test_respects_limit_parameter(self):
        """Confirm limit is passed through to the SQL query."""
        db = _mock_session_with_rows([])
        await vessel_service.get_latest_positions(db, limit=42)
        call_kwargs = db.execute.call_args
        # The second positional arg is the params dict
        params = call_kwargs[0][1]
        assert params["limit"] == 42


class TestGetVesselLatest:
    async def test_returns_none_when_not_found(self):
        result_mock = MagicMock()
        result_mock.fetchone.return_value = None
        db = AsyncMock()
        db.execute = AsyncMock(return_value=result_mock)

        result = await vessel_service.get_vessel_latest(db, "NOTEXIST")
        assert result is None

    async def test_returns_position_when_found(self):
        row = _make_mapping(
            id=1, timestamp=NOW, mmsi="123456789",
            vessel_name="MV TEST", vessel_type="Tanker",
            latitude=25.1, longitude=55.14, speed=8.0,
            heading=270.0, course=270.0, status="underway",
            destination="AEDXB", source="aisstream",
        )
        db = _mock_session_with_rows([row])
        result = await vessel_service.get_vessel_latest(db, "123456789")
        assert result is not None
        assert result.vessel_name == "MV TEST"
        assert result.source == "aisstream"


class TestGetVesselTrack:
    async def test_returns_empty_track_when_no_rows(self):
        db = _mock_session_with_rows([])
        result = await vessel_service.get_vessel_track(db, "123456789")
        assert result == []

    async def test_returns_track_points(self):
        rows = [
            _make_mapping(
                timestamp=NOW, latitude=1.26, longitude=103.82,
                speed=12.5, heading=45.0,
            ),
            _make_mapping(
                timestamp=NOW, latitude=1.25, longitude=103.81,
                speed=12.3, heading=44.0,
            ),
        ]
        db = _mock_session_with_rows(rows)
        result = await vessel_service.get_vessel_track(db, "123456789", hours=24)
        assert len(result) == 2
        assert result[0].latitude == 1.26

    async def test_passes_mmsi_and_hours_as_params(self):
        db = _mock_session_with_rows([])
        await vessel_service.get_vessel_track(db, "987654321", hours=48, limit=200)
        params = db.execute.call_args[0][1]
        assert params["mmsi"] == "987654321"
        assert params["hours"] == 48
        assert params["limit"] == 200


class TestInsertVesselPosition:
    async def test_inserts_single_position(self):
        db = AsyncMock()
        db.execute = AsyncMock()
        db.commit = AsyncMock()

        pos = {
            "mmsi": "123456789", "latitude": 1.26, "longitude": 103.82,
            "source": "aisstream",
        }
        await vessel_service.insert_vessel_position(db, pos)
        db.execute.assert_called_once()
        db.commit.assert_called_once()

    async def test_insert_uses_provided_timestamp(self):
        db = AsyncMock()
        db.execute = AsyncMock()
        db.commit = AsyncMock()

        pos = {
            "mmsi": "111", "latitude": 0.0, "longitude": 0.0,
            "timestamp": NOW, "source": "mock",
        }
        await vessel_service.insert_vessel_position(db, pos)
        params = db.execute.call_args[0][1]
        assert params["timestamp"] == NOW
        assert params["mmsi"] == "111"


class TestBulkInsertVesselPositions:
    async def test_empty_batch_returns_zero(self):
        db = AsyncMock()
        count = await vessel_service.bulk_insert_vessel_positions(db, [])
        assert count == 0
        db.execute.assert_not_called()

    async def test_inserts_correct_row_count(self):
        db = AsyncMock()
        db.execute = AsyncMock()
        db.commit = AsyncMock()

        positions = [
            {"mmsi": str(i), "latitude": float(i), "longitude": float(i), "source": "mock"}
            for i in range(5)
        ]
        count = await vessel_service.bulk_insert_vessel_positions(db, positions)
        assert count == 5
        db.execute.assert_called_once()
        db.commit.assert_called_once()


# ── flight_service ────────────────────────────────────────────────────────────

class TestGetLatestFlightPositions:
    async def test_returns_empty_list_when_no_rows(self):
        db = _mock_session_with_rows([])
        result = await flight_service.get_latest_positions(db)
        assert result == []

    async def test_returns_one_flight(self):
        row = _make_mapping(
            id=1, timestamp=NOW, icao24="abc123",
            callsign="TK1234", origin_country="Turkey",
            latitude=41.0, longitude=28.5, altitude=10000.0,
            on_ground=False, velocity=250.0, heading=90.0,
            vertical_rate=0.0, source="opensky",
        )
        db = _mock_session_with_rows([row])
        result = await flight_service.get_latest_positions(db)
        assert len(result) == 1
        assert result[0].icao24 == "abc123"
        assert result[0].callsign == "TK1234"

    async def test_on_ground_filter_adds_where_clause(self):
        """airborne_only=True should inject WHERE on_ground = FALSE."""
        db = _mock_session_with_rows([])
        await flight_service.get_latest_positions(db, airborne_only=True)
        sql_call = db.execute.call_args[0][0]
        assert "on_ground = FALSE" in str(sql_call)

    async def test_on_ground_false_omits_where_clause(self):
        db = _mock_session_with_rows([])
        await flight_service.get_latest_positions(db, airborne_only=False)
        sql_call = db.execute.call_args[0][0]
        assert "on_ground = FALSE" not in str(sql_call)


class TestGetFlightLatest:
    async def test_returns_none_when_not_found(self):
        result_mock = MagicMock()
        result_mock.fetchone.return_value = None
        db = AsyncMock()
        db.execute = AsyncMock(return_value=result_mock)

        result = await flight_service.get_flight_latest(db, "notfound")
        assert result is None

    async def test_returns_flight_when_found(self):
        row = _make_mapping(
            id=1, timestamp=NOW, icao24="abc123",
            callsign="TK1234", origin_country="Turkey",
            latitude=41.0, longitude=28.5, altitude=10000.0,
            on_ground=False, velocity=250.0, heading=90.0,
            vertical_rate=0.0, source="opensky",
        )
        db = _mock_session_with_rows([row])
        result = await flight_service.get_flight_latest(db, "abc123")
        assert result is not None
        assert result.origin_country == "Turkey"


class TestBulkUpsertFlightPositions:
    async def test_empty_batch_returns_zero(self):
        db = AsyncMock()
        count = await bulk_upsert_flight_positions(db, [])
        assert count == 0

    async def test_upserts_correct_row_count(self):
        db = AsyncMock()
        db.execute = AsyncMock()
        db.commit = AsyncMock()

        positions = [
            {"icao24": f"icao{i}", "on_ground": False, "source": "opensky"}
            for i in range(3)
        ]
        count = await bulk_upsert_flight_positions(db, positions)
        assert count == 3
        db.commit.assert_called_once()

    async def test_deduplicates_by_icao24_keeps_newest(self):
        """When the same icao24 appears twice, keep the row with the newer timestamp."""
        from datetime import datetime, timezone, timedelta
        db = AsyncMock()
        db.execute = AsyncMock()
        db.commit = AsyncMock()

        now = datetime.now(timezone.utc)
        older = now - timedelta(minutes=5)

        positions = [
            {"icao24": "abc123", "on_ground": False, "source": "opensky",
             "timestamp": older, "latitude": 40.0, "longitude": 10.0},
            {"icao24": "abc123", "on_ground": False, "source": "opensky",
             "timestamp": now, "latitude": 41.0, "longitude": 11.0},
        ]
        count = await bulk_upsert_flight_positions(db, positions)
        # Two inputs → deduplicated to 1 row
        assert count == 1
        rows_arg = db.execute.call_args[0][1]
        assert rows_arg[0]["latitude"] == 41.0  # newer position kept

    async def test_normalises_on_ground_flag(self):
        """on_ground should always be a bool in the upserted row."""
        db = AsyncMock()
        db.execute = AsyncMock()
        db.commit = AsyncMock()

        positions = [{"icao24": "abc", "on_ground": None, "source": "opensky"}]
        count = await bulk_upsert_flight_positions(db, positions)
        assert count == 1
        rows_arg = db.execute.call_args[0][1]
        assert rows_arg[0]["on_ground"] is False  # None → bool(None) = False

    async def test_alias_bulk_insert_still_works(self):
        """bulk_insert_flight_positions is kept as alias — old callers should work."""
        db = AsyncMock()
        count = await flight_service.bulk_insert_flight_positions(db, [])
        assert count == 0
