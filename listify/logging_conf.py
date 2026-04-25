"""
Logging configuration with correlation IDs.
"""
from __future__ import annotations

import logging
import sys
import uuid
from contextvars import ContextVar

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


def configure_logging() -> None:
    settings = get_settings()
    handler = logging.StreamHandler(sys.stdout)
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


# Configure at import for CLI usage
configure_logging()
