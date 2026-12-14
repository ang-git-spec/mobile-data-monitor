"""Injectable clock abstraction.

Session duration uses ``CLOCK_BOOTTIME`` so suspend time is included while manual wall-clock
changes are ignored. Wall-clock timestamps are stored separately in UTC for persistence and
display. Tests inject a fake implementation with the same interface.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Protocol

from ..domain.units import format_utc


class Clock(Protocol):
    """Minimal clock surface used by measurement and persistence services."""

    def monotonic(self) -> float:
        """Return a monotonic, suspend-excluding timestamp in seconds."""

    def boottime(self) -> float:
        """Return a monotonic timestamp that includes suspend time, in seconds."""

    def wall_time(self) -> datetime:
        """Return the current wall-clock time as an aware UTC datetime."""

    def now_utc_iso(self) -> str:
        """Return the current wall-clock time as an ISO 8601 UTC string."""


def _system_boottime() -> float:
    clock_gettime = getattr(time, "clock_gettime", None)
    boottime = getattr(time, "CLOCK_BOOTTIME", None)
    if clock_gettime is not None and boottime is not None:
        try:
            return float(clock_gettime(boottime))
        except OSError:
            pass
    return time.monotonic()


class SystemClock:
    """Production clock backed by the operating system."""

    def monotonic(self) -> float:
        """Return ``time.monotonic()`` seconds."""
        return time.monotonic()

    def boottime(self) -> float:
        """Return ``CLOCK_BOOTTIME`` seconds, falling back to monotonic time."""
        return _system_boottime()

    def wall_time(self) -> datetime:
        """Return the current UTC wall-clock time."""
        return datetime.now(timezone.utc)

    def now_utc_iso(self) -> str:
        """Return the current UTC time formatted with a trailing ``Z``."""
        return format_utc(self.wall_time())


__all__ = ["Clock", "SystemClock"]
