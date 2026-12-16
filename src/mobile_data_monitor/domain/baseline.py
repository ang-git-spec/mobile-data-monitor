"""Pure speed-baseline estimation and suspected drop detection.

A baseline requires at least ten minutes of active-transfer observations and is the
median of those 60-second rolling averages, not a single sample. After it exists it
adapts upward only, freezes while a suspected drop is active, and can be recalibrated
by the user. The detector flags a sustained drop during continuous active transfer and
requires recovery before another event, so one degradation produces one event.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from statistics import median

DEFAULT_MIN_OBSERVATION_SECONDS = 600
DEFAULT_MEDIAN_WINDOW = 5
DEFAULT_THRESHOLD_PERCENT = 50
DEFAULT_DURATION_SECONDS = 120
DEFAULT_SAMPLE_SECONDS = 60


@dataclass(frozen=True)
class BaselineEstimate:
    """One direction's current baseline and the evidence behind it."""

    direction: str
    mbps: float | None = None
    observation_seconds: int = 0
    sample_count: int = 0
    established_at_utc: str | None = None

    @property
    def is_established(self) -> bool:
        """Return True once at least ten minutes of active observations exist."""
        return self.mbps is not None


class BaselineEstimator:
    """Warm-up median, upward-only adaptation, freeze, and recalibration."""

    def __init__(
        self,
        direction: str = "down",
        min_observation_seconds: int = DEFAULT_MIN_OBSERVATION_SECONDS,
        median_window: int = DEFAULT_MEDIAN_WINDOW,
    ) -> None:
        if direction not in {"down", "up"}:
            raise ValueError("direction must be 'down' or 'up'")
        if min_observation_seconds <= 0:
            raise ValueError("min_observation_seconds must be positive")
        if median_window <= 0:
            raise ValueError("median_window must be positive")
        self.direction = direction
        self.min_observation_seconds = int(min_observation_seconds)
        self.median_window = int(median_window)
        self._warmup: list[float] = []
        self._recent: deque[float] = deque(maxlen=self.median_window)
        self._observation_seconds = 0
        self._sample_count = 0
        self._mbps: float | None = None
        self._established_at_utc: str | None = None
        self._frozen = False

    @classmethod
    def from_stored(
        cls,
        baseline=None,
        direction: str = "down",
        min_observation_seconds: int = DEFAULT_MIN_OBSERVATION_SECONDS,
        median_window: int = DEFAULT_MEDIAN_WINDOW,
    ) -> "BaselineEstimator":
        """Restore an estimator from a persisted ``SpeedBaseline`` row."""
        estimator = cls(
            direction=direction,
            min_observation_seconds=min_observation_seconds,
            median_window=median_window,
        )
        if baseline is not None:
            estimator._mbps = float(baseline.mbps)
            estimator._observation_seconds = int(baseline.observation_seconds)
            estimator._sample_count = int(baseline.sample_count)
            estimator._established_at_utc = baseline.established_at_utc
        return estimator

    @property
    def estimate(self) -> BaselineEstimate:
        """Return the current baseline estimate."""
        return BaselineEstimate(
            direction=self.direction,
            mbps=self._mbps,
            observation_seconds=self._observation_seconds,
            sample_count=self._sample_count,
            established_at_utc=self._established_at_utc,
        )

    @property
    def is_established(self) -> bool:
        """Return True once the warm-up requirement was met."""
        return self._mbps is not None

    @property
    def is_frozen(self) -> bool:
        """Return True while adaptation is suspended during a suspected drop."""
        return self._frozen

    def observe(
        self,
        mbps: float,
        active: bool = True,
        interval_seconds: int = DEFAULT_SAMPLE_SECONDS,
        now_utc: str | None = None,
    ) -> BaselineEstimate:
        """Add one 60-second window; idle and zero-speed windows are excluded."""
        speed = float(mbps)
        if not active or speed <= 0 or interval_seconds <= 0:
            return self.estimate
        self._observation_seconds += int(interval_seconds)
        self._sample_count += 1
        self._recent.append(speed)
        if self._mbps is None:
            self._warmup.append(speed)
            if self._observation_seconds >= self.min_observation_seconds:
                self._mbps = float(median(self._warmup))
                self._established_at_utc = now_utc
        elif not self._frozen:
            candidate = float(median(self._recent))
            if candidate > self._mbps:
                self._mbps = candidate
        return self.estimate

    def freeze(self) -> None:
        """Suspend adaptation while a suspected drop is active."""
        self._frozen = True

    def unfreeze(self) -> None:
        """Allow upward-only adaptation again after recovery."""
        self._frozen = False

    def recalibrate(self) -> BaselineEstimate:
        """Discard all observations so the next ten minutes establish a new baseline."""
        self._warmup.clear()
        self._recent.clear()
        self._observation_seconds = 0
        self._sample_count = 0
        self._mbps = None
        self._established_at_utc = None
        self._frozen = False
        return self.estimate


@dataclass(frozen=True)
class DropEvaluation:
    """One detector decision for a direction."""

    direction: str
    state: str = "idle"
    triggered: bool = False
    recovered: bool = False
    observed_mbps: float = 0.0
    baseline_mbps: float = 0.0
    threshold_mbps: float = 0.0
    low_seconds: int = 0


class SpeedDropDetector:
    """Sustained below-threshold detection with recovery hysteresis."""

    def __init__(
        self,
        direction: str = "down",
        threshold_percent: int = DEFAULT_THRESHOLD_PERCENT,
        duration_seconds: int = DEFAULT_DURATION_SECONDS,
    ) -> None:
        if direction not in {"down", "up"}:
            raise ValueError("direction must be 'down' or 'up'")
        self.direction = direction
        self.threshold_percent = self._validated_percent(threshold_percent)
        self.duration_seconds = self._validated_duration(duration_seconds)
        self._low_seconds = 0
        self._active = False
        self._last = DropEvaluation(direction=direction)

    @staticmethod
    def _validated_percent(value: int) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 100:
            raise ValueError("threshold_percent must be an integer from 1 to 100")
        return value

    @staticmethod
    def _validated_duration(value: int) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError("duration_seconds must be a positive integer")
        return value

    def configure(self, threshold_percent: int, duration_seconds: int) -> None:
        """Apply new user configuration without discarding recovered state."""
        self.threshold_percent = self._validated_percent(threshold_percent)
        self.duration_seconds = self._validated_duration(duration_seconds)

    @property
    def is_active(self) -> bool:
        """Return True while a suspected drop is ongoing."""
        return self._active

    @property
    def last_evaluation(self) -> DropEvaluation:
        """Return the most recent evaluation."""
        return self._last

    def observe(
        self,
        mbps: float,
        baseline_mbps: float | None,
        active_transfer: bool = True,
        interval_seconds: int = DEFAULT_SAMPLE_SECONDS,
    ) -> DropEvaluation:
        """Feed one 60-second window and return the detection decision."""
        observed = max(0.0, float(mbps))
        if baseline_mbps is None or baseline_mbps <= 0:
            self._last = DropEvaluation(
                direction=self.direction, observed_mbps=observed
            )
            return self._last
        baseline = float(baseline_mbps)
        threshold = baseline * self.threshold_percent / 100

        if self._active:
            if observed > threshold:
                self._active = False
                self._low_seconds = 0
                self._last = DropEvaluation(
                    direction=self.direction,
                    state="recovered",
                    recovered=True,
                    observed_mbps=observed,
                    baseline_mbps=baseline,
                    threshold_mbps=threshold,
                )
                return self._last
            self._last = DropEvaluation(
                direction=self.direction,
                state="active",
                observed_mbps=observed,
                baseline_mbps=baseline,
                threshold_mbps=threshold,
                low_seconds=self._low_seconds,
            )
            return self._last

        if not active_transfer:
            self._low_seconds = 0
            self._last = DropEvaluation(
                direction=self.direction,
                state="idle",
                observed_mbps=observed,
                baseline_mbps=baseline,
                threshold_mbps=threshold,
            )
            return self._last

        if observed <= threshold:
            self._low_seconds += max(1, int(interval_seconds))
            if self._low_seconds >= self.duration_seconds:
                self._active = True
                self._last = DropEvaluation(
                    direction=self.direction,
                    state="active",
                    triggered=True,
                    observed_mbps=observed,
                    baseline_mbps=baseline,
                    threshold_mbps=threshold,
                    low_seconds=self._low_seconds,
                )
                return self._last
            self._last = DropEvaluation(
                direction=self.direction,
                state="watching",
                observed_mbps=observed,
                baseline_mbps=baseline,
                threshold_mbps=threshold,
                low_seconds=self._low_seconds,
            )
            return self._last

        self._low_seconds = 0
        self._last = DropEvaluation(
            direction=self.direction,
            state="watching",
            observed_mbps=observed,
            baseline_mbps=baseline,
            threshold_mbps=threshold,
        )
        return self._last

    def reset(self) -> None:
        """Clear the low-duration accumulator and the active event state."""
        self._low_seconds = 0
        self._active = False
        self._last = DropEvaluation(direction=self.direction)

    def activate(self) -> None:
        """Restore the ongoing-event state after a restart or resume."""
        self._active = True


__all__ = [
    "DEFAULT_MIN_OBSERVATION_SECONDS",
    "DEFAULT_MEDIAN_WINDOW",
    "DEFAULT_THRESHOLD_PERCENT",
    "DEFAULT_DURATION_SECONDS",
    "BaselineEstimate",
    "BaselineEstimator",
    "DropEvaluation",
    "SpeedDropDetector",
]
