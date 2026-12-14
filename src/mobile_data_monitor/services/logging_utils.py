"""Local, stderr-only logging with rate limiting and no identifier leakage."""

from __future__ import annotations

import logging
import sys
import time
from typing import Callable


class RateLimiter:
    """Allow at most one message per key per interval."""

    def __init__(self, interval_seconds: float = 5.0, clock: Callable[[], float] | None = None):
        self.interval_seconds = interval_seconds
        self._clock = clock or time.monotonic
        self._last: dict[str, float] = {}

    def allow(self, key: str) -> bool:
        """Return True when the key has not been seen within the interval."""
        now = self._clock()
        previous = self._last.get(key)
        if previous is not None and now - previous < self.interval_seconds:
            return False
        self._last[key] = now
        return True


class DiagnosticLogger:
    """Rate-limited diagnostics writer that never forwards data off-device."""

    def __init__(
        self,
        name: str = "mobile_data_monitor",
        interval_seconds: float = 5.0,
        stream=None,
    ) -> None:
        self.rate_limiter = RateLimiter(interval_seconds)
        self.logger = logging.getLogger(name)
        self.logger.setLevel(logging.WARNING)
        self.logger.propagate = False
        if not self.logger.handlers:
            handler = logging.StreamHandler(stream or sys.stderr)
            handler.setFormatter(
                logging.Formatter("%(levelname)s %(name)s: %(message)s")
            )
            self.logger.addHandler(handler)

    def warning(self, code: str, message: str) -> None:
        """Write a rate-limited warning keyed by a stable diagnostic code."""
        if self.rate_limiter.allow(code):
            self.logger.warning("%s: %s", code, message)

    def error(self, code: str, message: str) -> None:
        """Write a rate-limited error keyed by a stable diagnostic code."""
        if self.rate_limiter.allow(code):
            self.logger.error("%s: %s", code, message)


_default_logger: DiagnosticLogger | None = None


def get_diagnostic_logger() -> DiagnosticLogger:
    """Return the process-wide diagnostic logger."""
    global _default_logger
    if _default_logger is None:
        _default_logger = DiagnosticLogger()
    return _default_logger


__all__ = ["RateLimiter", "DiagnosticLogger", "get_diagnostic_logger"]
