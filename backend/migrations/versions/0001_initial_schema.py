"""Initial schema — vessel_tracks, flight_tracks, geopolitical_events, weather_snapshots

Revision ID: 0001
Revises:
Create Date: 2026-04-19
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Enable extensions
    op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE")
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis CASCADE")

    # ── vessel_tracks ─────────────────────────────────────────────────────────
    # TimescaleDB rule: partition column (timestamp) MUST be part of the PK.
    # We use a composite PK (id, timestamp) with id as a BIGSERIAL sequence.
    op.execute("""
        CREATE TABLE vessel_tracks (
            id          BIGSERIAL,
            timestamp   TIMESTAMPTZ NOT NULL,
            mmsi        VARCHAR(15)  NOT NULL,
            vessel_name VARCHAR(255),
            vessel_type VARCHAR(100),
            latitude    FLOAT        NOT NULL,
            longitude   FLOAT        NOT NULL,
            speed       FLOAT,
            heading     FLOAT,
            course      FLOAT,
            status      VARCHAR(50),
            destination VARCHAR(255),
            draught     FLOAT,
            source      VARCHAR(50)  NOT NULL DEFAULT 'aishub',
            PRIMARY KEY (id, timestamp)
        )
    """)
    op.execute("""
        SELECT create_hypertable(
            'vessel_tracks', 'timestamp',
            chunk_time_interval => INTERVAL '1 day',
            if_not_exists => TRUE
        )
    """)
    op.execute("CREATE INDEX ix_vessel_tracks_mmsi ON vessel_tracks (mmsi)")
    op.execute("CREATE INDEX ix_vessel_tracks_mmsi_timestamp ON vessel_tracks (mmsi, timestamp DESC)")

    # ── flight_tracks ─────────────────────────────────────────────────────────
    op.execute("""
        CREATE TABLE flight_tracks (
            id              BIGSERIAL,
            timestamp       TIMESTAMPTZ NOT NULL,
            icao24          VARCHAR(10)  NOT NULL,
            callsign        VARCHAR(20),
            origin_country  VARCHAR(100),
            latitude        FLOAT,
            longitude       FLOAT,
            altitude        FLOAT,
            velocity        FLOAT,
            heading         FLOAT,
            vertical_rate   FLOAT,
            on_ground       BOOLEAN NOT NULL DEFAULT FALSE,
            source          VARCHAR(50) NOT NULL DEFAULT 'opensky',
            PRIMARY KEY (id, timestamp)
        )
    """)
    op.execute("""
        SELECT create_hypertable(
            'flight_tracks', 'timestamp',
            chunk_time_interval => INTERVAL '1 day',
            if_not_exists => TRUE
        )
    """)
    op.execute("CREATE INDEX ix_flight_tracks_icao24 ON flight_tracks (icao24)")
    op.execute("CREATE INDEX ix_flight_tracks_icao24_timestamp ON flight_tracks (icao24, timestamp DESC)")

    # ── geopolitical_events ───────────────────────────────────────────────────
    op.execute("""
        CREATE TABLE geopolitical_events (
            id          BIGSERIAL,
            timestamp   TIMESTAMPTZ  NOT NULL,
            event_type  VARCHAR(100) NOT NULL,
            source      VARCHAR(50)  NOT NULL,
            title       VARCHAR(500) NOT NULL,
            description TEXT,
            latitude    FLOAT,
            longitude   FLOAT,
            country     VARCHAR(100),
            severity    FLOAT,
            radius_km   FLOAT,
            url         VARCHAR(1000),
            expires_at  TIMESTAMPTZ,
            PRIMARY KEY (id, timestamp)
        )
    """)
    op.execute("""
        SELECT create_hypertable(
            'geopolitical_events', 'timestamp',
            chunk_time_interval => INTERVAL '7 days',
            if_not_exists => TRUE
        )
    """)
    op.execute("CREATE INDEX ix_geo_events_type_ts ON geopolitical_events (event_type, timestamp DESC)")

    # ── weather_snapshots ─────────────────────────────────────────────────────
    op.execute("""
        CREATE TABLE weather_snapshots (
            id              BIGSERIAL,
            timestamp       TIMESTAMPTZ NOT NULL,
            latitude        FLOAT       NOT NULL,
            longitude       FLOAT       NOT NULL,
            wind_speed_kmh  FLOAT,
            wind_direction  FLOAT,
            wave_height_m   FLOAT,
            visibility_km   FLOAT,
            precipitation_mm FLOAT,
            weather_code    INTEGER,
            is_forecast     BOOLEAN NOT NULL DEFAULT FALSE,
            PRIMARY KEY (id, timestamp)
        )
    """)
    op.execute("""
        SELECT create_hypertable(
            'weather_snapshots', 'timestamp',
            chunk_time_interval => INTERVAL '1 day',
            if_not_exists => TRUE
        )
    """)
    op.execute("CREATE INDEX ix_weather_lat_lon_ts ON weather_snapshots (latitude, longitude, timestamp DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS weather_snapshots CASCADE")
    op.execute("DROP TABLE IF EXISTS geopolitical_events CASCADE")
    op.execute("DROP TABLE IF EXISTS flight_tracks CASCADE")
    op.execute("DROP TABLE IF EXISTS vessel_tracks CASCADE")
