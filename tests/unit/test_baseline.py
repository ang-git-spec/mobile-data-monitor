"""US8 unit tests: baseline warm-up, upward-only adaptation, freeze, recalibration."""

from __future__ import annotations

import pytest

from mobile_data_monitor.domain.baseline import BaselineEstimator
from mobile_data_monitor.domain.models import SpeedBaseline


def _established(mbps: float = 10.0, samples: int = 10) -> BaselineEstimator:
    estimator = BaselineEstimator("down", median_window=3)
    for _ in range(samples):
        estimator.observe(mbps, now_utc="2026-12-14T16:00:00Z")
    return estimator


def test_warmup_requires_ten_minutes_and_uses_the_median() -> None:
    estimator = BaselineEstimator("down", median_window=3)
    speeds = [8.0, 10.0, 12.0, 10.0, 9.0, 11.0, 10.0, 13.0, 7.0, 10.0]
    for index, speed in enumerate(speeds[:-1]):
        estimate = estimator.observe(
            speed, now_utc=f"2026-12-14T16:{index:02d}:00Z"
        )
        assert estimate.is_established is False
        assert estimator.estimate.mbps is None
    assert estimator.estimate.observation_seconds == 540
    assert estimator.estimate.sample_count == 9

    estimate = estimator.observe(speeds[-1], now_utc="2026-12-14T16:10:00Z")
    assert estimate.is_established is True
    assert estimate.observation_seconds == 600
    assert estimate.sample_count == 10
    assert estimate.mbps == 10.0
    assert estimate.established_at_utc == "2026-12-14T16:10:00Z"


def test_idle_and_zero_speed_windows_are_excluded() -> None:
    estimator = BaselineEstimator("down")
    estimator.observe(0.0, active=True)
    estimator.observe(10.0, active=False)
    assert estimator.estimate.observation_seconds == 0
    assert estimator.estimate.sample_count == 0
    assert estimator.estimate.mbps is None


def test_adaptation_is_upward_only() -> None:
    estimator = _established(10.0)
    assert estimator.estimate.mbps == 10.0

    for _ in range(3):
        estimator.observe(5.0)
    assert estimator.estimate.mbps == 10.0

    for _ in range(3):
        estimator.observe(20.0)
    assert estimator.estimate.mbps == 20.0
    assert estimator.estimate.sample_count == 16


def test_freeze_during_drop_blocks_adaptation_until_unfrozen() -> None:
    estimator = _established(10.0)
    estimator.freeze()
    for _ in range(3):
        estimator.observe(30.0)
    assert estimator.estimate.mbps == 10.0
    assert estimator.estimate.sample_count == 13
    assert estimator.is_frozen is True

    estimator.unfreeze()
    for _ in range(3):
        estimator.observe(30.0)
    assert estimator.estimate.mbps == 30.0


def test_recalibration_discards_everything() -> None:
    estimator = _established(10.0)
    estimate = estimator.recalibrate()
    assert estimate.mbps is None
    assert estimate.observation_seconds == 0
    assert estimate.sample_count == 0
    assert estimate.established_at_utc is None


def test_from_stored_restores_a_persisted_baseline() -> None:
    stored = SpeedBaseline(
        connection_id=1,
        direction="up",
        mbps=7.5,
        observation_seconds=900,
        sample_count=15,
        established_at_utc="2026-12-14T15:00:00Z",
        updated_at_utc="2026-12-14T15:10:00Z",
    )
    estimator = BaselineEstimator.from_stored(stored, direction="up")
    estimate = estimator.estimate
    assert estimate.mbps == 7.5
    assert estimate.observation_seconds == 900
    assert estimate.sample_count == 15
    assert estimate.established_at_utc == "2026-12-14T15:00:00Z"
    assert estimator.is_established is True


def test_invalid_configuration_is_rejected() -> None:
    with pytest.raises(ValueError):
        BaselineEstimator("sideways")
    with pytest.raises(ValueError):
        BaselineEstimator("down", min_observation_seconds=0)
    with pytest.raises(ValueError):
        BaselineEstimator("down", median_window=0)
