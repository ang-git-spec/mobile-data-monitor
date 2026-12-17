"""Pure measurement math: byte deltas, rolling windows, and continuity handling.

The tracker consumes one raw counter reading per active second. It never touches SQLite, GTK,
or sysfs. The three-sample window feeds the live display; the sixty-sample window feeds
baseline and drop evaluation and excludes idle intervals.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Deque

from .units import byte_delta_to_mbps

DEFAULT_DISPLAY_WINDOW = 3
DEFAULT_EVALUATION_WINDOW = 60
DEFAULT_DISCONTINUITY_SECONDS = 5.0


class RollingAverage:
    """A fixed-size rolling arithmetic mean."""

    def __init__(self, size: int) -> None:
        if size <= 0:
            raise ValueError("window size must be positive")
        self.size = size
        self._values: Deque[float] = deque(maxlen=size)

    def add(self, value: float) -> None:
        """Append one non-negative value, evicting the oldest when full."""
        if value < 0:
            raise ValueError("rolling values must be non-negative")
        self._values.append(float(value))

    def clear(self) -> None:
        """Discard every buffered value, for example after a discontinuity."""
        self._values.clear()

    def average(self) -> float:
        """Return the mean of the buffered values, or zero when empty."""
        if not self._values:
            return 0.0
        return sum(self._values) / len(self._values)

    def __len__(self) -> int:
        return len(self._values)


@dataclass(frozen=True)
class MeasurementUpdate:
    """One processed counter interval."""

    elapsed_seconds: float
    rx_delta_bytes: int
    tx_delta_bytes: int
    rx_bytes_total: int
    tx_bytes_total: int
    instant_down_mbps: float
    instant_up_mbps: float
    down_mbps: float
    up_mbps: float
    eval_down_mbps: float
    eval_up_mbps: float
    counter_reset: bool = False
    discontinuity: bool = False
    gap_kind: str | None = None

    @property
    def total_bytes(self) -> int:
        """Return cumulative downloaded plus uploaded bytes."""
        return self.rx_bytes_total + self.tx_bytes_total


def elapsed_seconds(previous: float, current: float) -> float:
    """Return a non-negative elapsed interval between two monotonic readings."""
    return max(0.0, float(current) - float(previous))


def is_discontinuity(
    previous: float, current: float, threshold: float = DEFAULT_DISCONTINUITY_SECONDS
) -> bool:
    """Return True when a reading interval exceeds the continuity threshold."""
    return elapsed_seconds(previous, current) > threshold


class MeasurementTracker:
    """Stateful byte-counter tracker for one active session."""

    def __init__(
        self,
        display_window: int = DEFAULT_DISPLAY_WINDOW,
        evaluation_window: int = DEFAULT_EVALUATION_WINDOW,
        discontinuity_seconds: float = DEFAULT_DISCONTINUITY_SECONDS,
    ) -> None:
        self.discontinuity_seconds = discontinuity_seconds
        self.rx_bytes_total = 0
        self.tx_bytes_total = 0
        self._previous_rx: int | None = None
        self._previous_tx: int | None = None
        self._previous_time: float | None = None
        self._display_down = RollingAverage(display_window)
        self._display_up = RollingAverage(display_window)
        self._eval_down = RollingAverage(evaluation_window)
        self._eval_up = RollingAverage(evaluation_window)
        self.counter_reset_count = 0
        self.discontinuity_count = 0

    @property
    def started(self) -> bool:
        """Return True once a baseline reading has been recorded."""
        return self._previous_time is not None

    def start(self, rx_bytes: int, tx_bytes: int, read_at_monotonic: float) -> None:
        """Record the baseline counters and reset all session totals and windows."""
        self._validate_counters(rx_bytes, tx_bytes)
        self.rx_bytes_total = 0
        self.tx_bytes_total = 0
        self._previous_rx = int(rx_bytes)
        self._previous_tx = int(tx_bytes)
        self._previous_time = float(read_at_monotonic)
        self._display_down.clear()
        self._display_up.clear()
        self._eval_down.clear()
        self._eval_up.clear()
        self.counter_reset_count = 0
        self.discontinuity_count = 0

    def rebase(
        self, rx_bytes: int, tx_bytes: int, read_at_monotonic: float
    ) -> None:
        """Set a new counter baseline without discarding accumulated session totals.

        This is used only after an explicitly confirmed connection change, so traffic
        seen on the new link before confirmation is never attributed to the session.
        """
        if not self.started:
            self.start(rx_bytes, tx_bytes, read_at_monotonic)
            return
        self._validate_counters(rx_bytes, tx_bytes)
        self._previous_rx = int(rx_bytes)
        self._previous_tx = int(tx_bytes)
        self._previous_time = float(read_at_monotonic)
        self._display_down.clear()
        self._display_up.clear()
        self._eval_down.clear()
        self._eval_up.clear()

    def resume(
        self,
        rx_bytes: int,
        tx_bytes: int,
        read_at_monotonic: float,
        rx_bytes_total: int,
        tx_bytes_total: int,
    ) -> None:
        """Restore an interrupted session's totals and set a fresh counter baseline.

        Counters may have advanced arbitrarily while the app was down (or restarted),
        so the current reading becomes the new baseline and nothing is attributed to
        the session until the next reading. Accumulated totals come from the durable
        checkpoint rather than from this process's memory.
        """
        self._validate_counters(rx_bytes, tx_bytes)
        self._validate_counters(rx_bytes_total, tx_bytes_total)
        self.start(rx_bytes, tx_bytes, read_at_monotonic)
        self.rx_bytes_total = int(rx_bytes_total)
        self.tx_bytes_total = int(tx_bytes_total)

    def update(
        self, rx_bytes: int, tx_bytes: int, read_at_monotonic: float
    ) -> MeasurementUpdate:
        """Process one counter reading and return deltas, totals, and speeds."""
        if not self.started:
            raise RuntimeError("MeasurementTracker.start() must be called first")
        self._validate_counters(rx_bytes, tx_bytes)
        assert self._previous_rx is not None
        assert self._previous_tx is not None
        assert self._previous_time is not None

        elapsed = elapsed_seconds(self._previous_time, read_at_monotonic)
        if elapsed <= 0:
            return self._snapshot_update(0.0, 0, 0)

        if elapsed > self.discontinuity_seconds:
            self.discontinuity_count += 1
            self._display_down.clear()
            self._display_up.clear()
            self._eval_down.clear()
            self._eval_up.clear()
            self._previous_rx = int(rx_bytes)
            self._previous_tx = int(tx_bytes)
            self._previous_time = float(read_at_monotonic)
            return self._snapshot_update(
                elapsed, 0, 0, discontinuity=True, gap_kind="suspend"
            )

        if int(rx_bytes) < self._previous_rx or int(tx_bytes) < self._previous_tx:
            # A lower value means the interface or kernel reset its counters. Add nothing,
            # report zero speed for this interval, and rebase on the new values.
            self.counter_reset_count += 1
            self._previous_rx = int(rx_bytes)
            self._previous_tx = int(tx_bytes)
            self._previous_time = float(read_at_monotonic)
            self._display_down.add(0.0)
            self._display_up.add(0.0)
            return self._snapshot_update(
                elapsed, 0, 0, counter_reset=True, gap_kind="counter_reset"
            )

        rx_delta = int(rx_bytes) - self._previous_rx
        tx_delta = int(tx_bytes) - self._previous_tx
        self.rx_bytes_total += rx_delta
        self.tx_bytes_total += tx_delta

        down_mbps = byte_delta_to_mbps(rx_delta, elapsed)
        up_mbps = byte_delta_to_mbps(tx_delta, elapsed)
        self._display_down.add(down_mbps)
        self._display_up.add(up_mbps)
        if rx_delta > 0:
            self._eval_down.add(down_mbps)
        if tx_delta > 0:
            self._eval_up.add(up_mbps)

        self._previous_rx = int(rx_bytes)
        self._previous_tx = int(tx_bytes)
        self._previous_time = float(read_at_monotonic)
        return self._snapshot_update(
            elapsed, rx_delta, tx_delta, down_mbps=down_mbps, up_mbps=up_mbps
        )

    def _snapshot_update(
        self,
        elapsed: float,
        rx_delta: int,
        tx_delta: int,
        down_mbps: float = 0.0,
        up_mbps: float = 0.0,
        counter_reset: bool = False,
        discontinuity: bool = False,
        gap_kind: str | None = None,
    ) -> MeasurementUpdate:
        return MeasurementUpdate(
            elapsed_seconds=elapsed,
            rx_delta_bytes=rx_delta,
            tx_delta_bytes=tx_delta,
            rx_bytes_total=self.rx_bytes_total,
            tx_bytes_total=self.tx_bytes_total,
            instant_down_mbps=down_mbps,
            instant_up_mbps=up_mbps,
            down_mbps=self._display_down.average(),
            up_mbps=self._display_up.average(),
            eval_down_mbps=self._eval_down.average(),
            eval_up_mbps=self._eval_up.average(),
            counter_reset=counter_reset,
            discontinuity=discontinuity,
            gap_kind=gap_kind,
        )

    @staticmethod
    def _validate_counters(rx_bytes: int, tx_bytes: int) -> None:
        if not isinstance(rx_bytes, int) or isinstance(rx_bytes, bool) or rx_bytes < 0:
            raise ValueError("rx_bytes must be a non-negative integer")
        if not isinstance(tx_bytes, int) or isinstance(tx_bytes, bool) or tx_bytes < 0:
            raise ValueError("tx_bytes must be a non-negative integer")


__all__ = [
    "DEFAULT_DISPLAY_WINDOW",
    "DEFAULT_EVALUATION_WINDOW",
    "DEFAULT_DISCONTINUITY_SECONDS",
    "RollingAverage",
    "MeasurementUpdate",
    "MeasurementTracker",
    "elapsed_seconds",
    "is_discontinuity",
]
