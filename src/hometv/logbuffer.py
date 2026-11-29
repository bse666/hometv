"""Keep the most recent log lines in memory for the status page."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque


class LogBuffer(logging.Handler):
    def __init__(self, capacity: int = 1000):
        super().__init__(level=logging.INFO)
        self.records: deque[dict] = deque(maxlen=capacity)
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
        except Exception:  # never let logging break the service
            message = str(record.msg)
        if record.exc_info and record.exc_info[1] is not None:
            message += f" ({type(record.exc_info[1]).__name__}: {record.exc_info[1]})"
        with self._lock:
            self.records.append({
                "time": record.created, "level": record.levelname,
                "logger": record.name, "message": message,
            })

    def tail(self, limit: int = 200, min_level: str = "INFO") -> list[dict]:
        threshold = logging.getLevelName(min_level.upper())
        if not isinstance(threshold, int):
            threshold = logging.INFO
        with self._lock:
            items = [r for r in self.records if logging.getLevelName(r["level"]) >= threshold]
        return items[-limit:]


_buffer: LogBuffer | None = None


def install() -> LogBuffer:
    """Attach one shared buffer to the root logger (idempotent)."""
    global _buffer
    if _buffer is None:
        _buffer = LogBuffer()
        _buffer.setFormatter(logging.Formatter())
        root = logging.getLogger()
        root.addHandler(_buffer)
        if root.level > logging.INFO or root.level == logging.NOTSET:
            root.setLevel(logging.INFO)
    return _buffer


def format_time(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
