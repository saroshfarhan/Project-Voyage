from datetime import datetime

from sqlalchemy import BigInteger, Boolean, Float, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class FlightLatest(Base):
    """
    One row per aircraft (icao24), updated in-place via UPSERT.

    Unlike the old flight_tracks hypertable (which appended every OpenSky
    snapshot and grew at ~3 GB/day), this table always contains exactly one
    row per aircraft regardless of how long the service has been running.
    Total size is permanently ~2 MB for the ~10k–15k aircraft OpenSky tracks.

    Trade-off: no flight history. If you need historical tracks for a specific
    flight, query OpenSky's historical API directly. For the live map view and
    ML feature engineering at "current moment", this table is sufficient.
    """

    __tablename__ = "flight_latest"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(nullable=False)
    icao24: Mapped[str] = mapped_column(String(10), nullable=False)
    callsign: Mapped[str | None] = mapped_column(String(20))
    origin_country: Mapped[str | None] = mapped_column(String(100))
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    altitude: Mapped[float | None] = mapped_column(Float)
    velocity: Mapped[float | None] = mapped_column(Float)
    heading: Mapped[float | None] = mapped_column(Float)
    vertical_rate: Mapped[float | None] = mapped_column(Float)
    on_ground: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(50), default="opensky")

    __table_args__ = (
        UniqueConstraint("icao24", name="uq_flight_latest_icao24"),
        Index("ix_flight_latest_on_ground", "on_ground"),
    )
