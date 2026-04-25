"""
Simple retry utilities with exponential backoff.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, TypeVar

logger = logging.getLogger(__name__)
T = TypeVar("T")


def retry(
    func: Callable[[], T],
    attempts: int = 3,
    backoff_factor: float = 0.5,
) -> T:
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return func()
        except Exception as exc:  # pragma: no cover - defensive
            last_exc = exc
            sleep_time = backoff_factor * (2 ** (attempt - 1))
            logger.warning("Retry %s/%s failed: %s; sleeping %.2fs", attempt, attempts, exc, sleep_time)
            time.sleep(sleep_time)
    assert last_exc
    raise last_exc
