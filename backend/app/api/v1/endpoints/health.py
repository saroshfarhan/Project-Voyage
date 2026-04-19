from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.redis import get_all_last_fetches

router = APIRouter()

# All sources tracked via voyage:last_fetch:{source} in Redis
_SOURCES = ["opensky", "openmeteo", "gdelt", "hapi", "aisstream"]


@router.get("/db")
async def db_health(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Check PostgreSQL connectivity and TimescaleDB extension."""
    result = await db.execute(text("SELECT version()"))
    pg_version = result.scalar()

    ts_result = await db.execute(
        text("SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'")
    )
    ts_version = ts_result.scalar()

    return {
        "postgresql": pg_version,
        "timescaledb": ts_version or "not installed",
        "status": "ok",
    }


@router.get("/freshness")
async def data_freshness() -> dict[str, Any]:
    """
    Return the age of the most recent successful data fetch for each source.

    Freshness is stored in Redis under voyage:last_fetch:{source} by the
    ARQ cron workers after each successful pull. The value survives worker
    restarts so you can always see when data was last refreshed.

    Response fields per source:
      last_fetch   — ISO-8601 UTC timestamp of the last successful fetch,
                     or null if never fetched since Redis was last cleared
      age_seconds  — seconds since that fetch, or null
      status       — "ok" (< 2h), "stale" (2–24h), "unknown" (never fetched)
    """
    fetches = await get_all_last_fetches(_SOURCES)
    now = datetime.now(timezone.utc)

    result: dict[str, Any] = {}
    for source, last_fetch_iso in fetches.items():
        if last_fetch_iso is None:
            result[source] = {"last_fetch": None, "age_seconds": None, "status": "unknown"}
            continue

        try:
            last_fetch_dt = datetime.fromisoformat(last_fetch_iso)
            age_seconds = (now - last_fetch_dt).total_seconds()
            if age_seconds < 7_200:        # < 2 hours
                status = "ok"
            elif age_seconds < 86_400:     # < 24 hours
                status = "stale"
            else:
                status = "outdated"
        except ValueError:
            age_seconds = None
            status = "unknown"

        result[source] = {
            "last_fetch": last_fetch_iso,
            "age_seconds": round(age_seconds) if age_seconds is not None else None,
            "status": status,
        }

    return {"sources": result, "checked_at": now.isoformat()}
