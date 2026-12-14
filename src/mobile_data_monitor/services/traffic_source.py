"""Read Linux per-interface byte counters from sysfs.

Only the two counter files for the designated interface are opened. There is no packet capture,
no root requirement, and no fallback to another interface.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..domain.measurement import DEFAULT_DISCONTINUITY_SECONDS, is_discontinuity
from .clock import Clock, SystemClock

SYSFS_NET_ROOT = Path("/sys/class/net")
COUNTER_NAMES = ("rx_bytes", "tx_bytes")


@dataclass(frozen=True)
class CounterSample:
    """One successful pair of cumulative counters.

    ``read_at_monotonic`` is a monotonic boottime reading: it advances across suspend and is
    immune to manual wall-clock changes, so elapsed intervals match session duration.
    """

    interface_name: str
    rx_bytes: int
    tx_bytes: int
    read_at_monotonic: float


class TrafficSourceError(Exception):
    """Base class for typed counter-read failures."""

    kind = "traffic_source_error"

    def __init__(self, message: str, *, path: str | None = None) -> None:
        super().__init__(message)
        self.path = path


class InterfaceMissingError(TrafficSourceError):
    """The interface or one of its counter files no longer exists."""

    kind = "interface_missing"


class PermissionDeniedError(TrafficSourceError):
    """The counter file exists but is not readable by this user."""

    kind = "permission_denied"


class MalformedValueError(TrafficSourceError):
    """A counter file did not contain a valid unsigned integer."""

    kind = "malformed_value"


class CounterReadError(TrafficSourceError):
    """An unexpected I/O error occurred while reading a counter."""

    kind = "io_error"


class TrafficSource:
    """Read cumulative byte counters for one NetworkManager interface."""

    def __init__(
        self,
        sysfs_root: str | Path = SYSFS_NET_ROOT,
        clock: Clock | None = None,
        discontinuity_seconds: float = DEFAULT_DISCONTINUITY_SECONDS,
    ) -> None:
        self.sysfs_root = Path(sysfs_root)
        self.clock = clock or SystemClock()
        self.discontinuity_seconds = discontinuity_seconds

    def read_counters(self, interface_name: str) -> CounterSample:
        """Read ``rx_bytes`` and ``tx_bytes`` once and return a typed sample."""
        self._validate_interface_name(interface_name)
        base = self.sysfs_root / interface_name / "statistics"
        rx_bytes = self._read_uint(base / "rx_bytes")
        tx_bytes = self._read_uint(base / "tx_bytes")
        return CounterSample(
            interface_name=interface_name,
            rx_bytes=rx_bytes,
            tx_bytes=tx_bytes,
            read_at_monotonic=self.clock.boottime(),
        )

    def interval_is_discontinuous(self, previous: float, current: float) -> bool:
        """Return True when two readings are more than five seconds apart."""
        return is_discontinuity(previous, current, self.discontinuity_seconds)

    @staticmethod
    def _validate_interface_name(interface_name: str) -> None:
        if not isinstance(interface_name, str) or not interface_name:
            raise InterfaceMissingError("interface name is empty")
        if "/" in interface_name or interface_name in {".", ".."}:
            raise InterfaceMissingError(
                f"invalid interface name: {interface_name!r}"
            )

    @staticmethod
    def _read_uint(path: Path) -> int:
        try:
            text = path.read_text(encoding="ascii").strip()
        except FileNotFoundError as exc:
            raise InterfaceMissingError(
                "counter file is missing", path=str(path)
            ) from exc
        except PermissionError as exc:
            raise PermissionDeniedError(
                "counter file is not readable", path=str(path)
            ) from exc
        except OSError as exc:
            raise CounterReadError(
                f"counter read failed: {exc}", path=str(path)
            ) from exc
        try:
            value = int(text, 10)
        except (TypeError, ValueError) as exc:
            raise MalformedValueError(
                "counter value is malformed", path=str(path)
            ) from exc
        if value < 0:
            raise MalformedValueError(
                "counter value is negative", path=str(path)
            )
        return value


__all__ = [
    "SYSFS_NET_ROOT",
    "COUNTER_NAMES",
    "CounterSample",
    "TrafficSourceError",
    "InterfaceMissingError",
    "PermissionDeniedError",
    "MalformedValueError",
    "CounterReadError",
    "TrafficSource",
]
