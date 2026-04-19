import logging
import sys

import structlog

# Paths that are probed constantly by Docker/K8s — suppress their access logs
_SILENT_PATHS = {"/health", "/ready", "/metrics"}

# Third-party loggers that are too chatty at INFO level.
# Set to WARNING so real errors still surface but routine chatter is dropped.
_QUIET_LOGGERS = [
    "aiokafka",
    "aiokafka.consumer.group_coordinator",
    "aiokafka.consumer.fetcher",
    "kafka",
    "arq.worker",    # prints "Starting worker for N functions" at INFO — not useful
    "httpx",         # prints every HTTP request/response line — too noisy
    "httpcore",      # underlying transport layer for httpx — even noisier
    "websockets",    # prints connect/disconnect/ping frames at DEBUG/INFO
]


class _SilenceProbes(logging.Filter):
    """Drop uvicorn access-log records for health/readiness probe endpoints."""

    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn access log args: (client, method, path, http_version, status)
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3:
            path: str = str(args[2])
            return path.split("?")[0] not in _SILENT_PATHS
        return True


def setup_logging(debug: bool = False) -> None:
    log_level = logging.DEBUG if debug else logging.INFO

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.dev.ConsoleRenderer() if debug else structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
    )

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=log_level,
    )

    # Silence health probe spam in uvicorn access logs
    logging.getLogger("uvicorn.access").addFilter(_SilenceProbes())

    # Silence noisy third-party libraries — only show warnings and above
    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


logger = structlog.get_logger()
