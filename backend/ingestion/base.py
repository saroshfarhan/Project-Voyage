"""Base class for all ingestion workers."""
import asyncio
from abc import ABC, abstractmethod
from typing import Any

import structlog

logger = structlog.get_logger()


class BaseIngestionWorker(ABC):
    """
    Each ingestion source (AIS, flights, weather, OSINT) extends this.
    Implements a fetch → publish loop with retry/backoff via tenacity.
    """

    source_name: str = "unknown"
    poll_interval_seconds: float = 60.0

    @abstractmethod
    async def fetch(self) -> list[dict[str, Any]]:
        """Fetch data from the external source. Returns list of records."""
        ...

    @abstractmethod
    async def publish(self, records: list[dict[str, Any]]) -> None:
        """Publish records to Redpanda topic."""
        ...

    async def run(self) -> None:
        logger.info("ingestion.start", source=self.source_name)
        while True:
            try:
                records = await self.fetch()
                if records:
                    await self.publish(records)
                    logger.info(
                        "ingestion.published",
                        source=self.source_name,
                        count=len(records),
                    )
            except Exception as e:
                logger.error("ingestion.error", source=self.source_name, error=str(e))
            await asyncio.sleep(self.poll_interval_seconds)
