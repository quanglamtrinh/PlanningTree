from __future__ import annotations

import logging
from collections import Counter
from threading import Lock
from typing import Any


_COUNTERS: Counter[str] = Counter()
_COUNTER_LOCK = Lock()
_LOGGER_CONFIGURED = False


def configure_logging() -> None:
    global _LOGGER_CONFIGURED
    if _LOGGER_CONFIGURED:
        return
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    _LOGGER_CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    configure_logging()
    return logging.getLogger(name)


def inc(metric: str, amount: int = 1) -> None:
    with _COUNTER_LOCK:
        _COUNTERS[metric] += amount


def snapshot_counters() -> dict[str, int]:
    with _COUNTER_LOCK:
        return dict(_COUNTERS)


def reset_counters() -> None:
    with _COUNTER_LOCK:
        _COUNTERS.clear()

