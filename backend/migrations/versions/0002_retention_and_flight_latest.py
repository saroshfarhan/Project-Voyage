"""
Storage optimisation — retention policies + flight_latest upsert table.

Why this migration?

  1. flight_tracks was a TimescaleDB hypertable appending every OpenSky
     snapshot (10k–15k aircraft / minute). That's ~3 GB/day on a laptop.
     We don't need flight history for Phase 1 — the map just needs current
     positions. Replaced with flight_latest: one row per icao24, updated
     in-place via UPSERT. Storage is permanently ~2 MB regardless of uptime.

  2. vessel_tracks and weather_snapshots grow continuously. TimescaleDB's
     retention policy drops whole chunks automatically — no DELETE scans,
     no vacuum pressure. 7 days of vessel history is enough for anomaly
     detection training; weather beyond 7 days is stale for ML features.

  3. geopolitical_events are low-volume but we don't need events from
     >90 days ago for route risk scoring.

Revision ID: 0002
Revises: 0001
Create Date: 2026-04-19
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── 1. Replace flight_tracks hypertable with a flat upsert table ─────────
    # The hypertable grew at ~3 GB/day.  A single-row-per-aircraft table is
    # always ~2 MB regardless of how long the service has been running.
    op.execute("DROP TABLE IF EXISTS flight_tracks CASCADE")

    op.execute("""
        CREATE TABLE flight_latest (
            id              BIGSERIAL PRIMARY KEY,
            timestamp       TIMESTAMPTZ  NOT NULL,
            icao24          VARCHAR(10)  NOT NULL UNIQUE,
            callsign        VARCHAR(20),
            origin_country  VARCHAR(100),
            latitude        FLOAT,
            longitude       FLOAT,
            altitude        FLOAT,
            velocity        FLOAT,
            heading         FLOAT,
            vertical_rate   FLOAT,
            on_ground       BOOLEAN NOT NULL DEFAULT FALSE,
            source          VARCHAR(50)  NOT NULL DEFAULT 'opensky'
        )
    """)
    # Index for the common "show only airborne" filter
    op.execute("CREATE INDEX ix_flight_latest_on_ground ON flight_latest (on_ground)")

    # ── 2. Add TimescaleDB retention policies ─────────────────────────────────
    # Policies run as background jobs; old chunks are dropped automatically.
    # No impact on query performance — TimescaleDB uses chunk-level pruning.
    op.execute("""
        SELECT add_retention_policy(
            'vessel_tracks',
            INTERVAL '7 days',
            if_not_exists => TRUE
        )
    """)
    op.execute("""
        SELECT add_retention_policy(
            'weather_snapshots',
            INTERVAL '7 days',
            if_not_exists => TRUE
        )
    """)
    op.execute("""
        SELECT add_retention_policy(
            'geopolitical_events',
            INTERVAL '90 days',
            if_not_exists => TRUE
        )
    """)

    # ── 3. Enable TimescaleDB compression on vessel_tracks ────────────────────
    # Chunks older than 1 day are compressed ~10:1.  Read performance for
    # recent data (DISTINCT ON queries) is unaffected since recent chunks
    # are never compressed.
    op.execute("""
        ALTER TABLE vessel_tracks SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'mmsi'
        )
    """)
    op.execute("""
        SELECT add_compression_policy(
            'vessel_tracks',
            INTERVAL '1 day',
            if_not_exists => TRUE
        )
    """)


def downgrade() -> None:
    # Remove compression policy first (must precede disabling compression)
    op.execute("""
        SELECT remove_compression_policy('vessel_tracks', if_exists => TRUE)
    """)
    op.execute("""
        ALTER TABLE vessel_tracks SET (timescaledb.compress = false)
    """)

    # Remove retention policies
    op.execute("""
        SELECT remove_retention_policy('geopolitical_events', if_exists => TRUE)
    """)
    op.execute("""
        SELECT remove_retention_policy('weather_snapshots', if_exists => TRUE)
    """)
    op.execute("""
        SELECT remove_retention_policy('vessel_tracks', if_exists => TRUE)
    """)

    # Restore flight_tracks hypertable
    op.execute("DROP TABLE IF EXISTS flight_latest CASCADE")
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
