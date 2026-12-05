"""
Logging configuration with correlation IDs.

Set LOG_FORMAT=json (the default on Lambda) to emit one JSON object per line so
CloudWatch Logs Insights can filter on level, logger and correlation_id.
"""
from __future__ import annotations

import json
import logging
import sys
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

from .config import get_settings

_correlation_id: ContextVar[str] = ContextVar("correlation_id", default=str(uuid.uuid4()))


def get_correlation_id() -> str:
    return _correlation_id.get()


def set_correlation_id(value: str | None = None) -> str:
    new_value = value or str(uuid.uuid4())
    _correlation_id.set(new_value)
    return new_value


class CorrelationIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:  # pragma: no cover - simple passthrough
        record.correlation_id = get_correlation_id()
        return True


class JsonFormatter(logging.Formatter):
    """Single-line JSON log records for CloudWatch."""

    EXTRA_FIELDS = ("job_id", "item_index", "media_key", "status", "duration_ms")

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", None),
        }
        for field in self.EXTRA_FIELDS:
            if hasattr(record, field):
                payload[field] = getattr(record, field)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging() -> None:
    settings = get_settings()
    handler = logging.StreamHandler(sys.stdout)
    if settings.LOG_FORMAT == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s %(levelname)s [%(correlation_id)s] %(name)s - %(message)s",
                datefmt="%Y-%m-%dT%H:%M:%S",
            )
        )
    handler.addFilter(CorrelationIdFilter())

    root = logging.getLogger()
    root.setLevel(settings.LOG_LEVEL.upper())
    root.handlers.clear()
    root.addHandler(handler)
    # botocore is noisy at INFO; keep our own logs readable.
    logging.getLogger("botocore").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


# Configure at import for CLI usage
configure_logging()
