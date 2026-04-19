from datetime import datetime

from sqlalchemy import BigInteger, Float, Index, PrimaryKeyConstraint, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class VesselTrack(Base):
    """
    TimescaleDB hypertable partitioned by timestamp.
    Composite PK (id, timestamp) required by TimescaleDB.
    """

    __tablename__ = "vessel_tracks"

    id: Mapped[int] = mapped_column(BigInteger, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(nullable=False)
    mmsi: Mapped[str] = mapped_column(String(15), nullable=False)
    vessel_name: Mapped[str | None] = mapped_column(String(255))
    vessel_type: Mapped[str | None] = mapped_column(String(100))
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    speed: Mapped[float | None] = mapped_column(Float)
    heading: Mapped[float | None] = mapped_column(Float)
    course: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str | None] = mapped_column(String(50))
    destination: Mapped[str | None] = mapped_column(String(255))
    draught: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(50), default="aishub")

    __table_args__ = (
        PrimaryKeyConstraint("id", "timestamp"),
        Index("ix_vessel_tracks_mmsi", "mmsi"),
        Index("ix_vessel_tracks_mmsi_timestamp", "mmsi", "timestamp"),
    )
