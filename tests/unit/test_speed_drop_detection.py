"""US8 unit tests: sustained-drop detection, brief dips, idle, and sparse traffic."""

from __future__ import annotations

import pytest

from mobile_data_monitor.domain.baseline import SpeedDropDetector

BASELINE = 10.0


def _detector(**kwargs) -> SpeedDropDetector:
    return SpeedDropDetector(direction="down", **kwargs)


def test_sustained_drop_triggers_once_after_two_minutes() -> None:
    detector = _detector()
    first = detector.observe(4.0, BASELINE, active_transfer=True)
    assert first.triggered is False
    assert first.state == "watching"
    assert first.low_seconds == 60

    second = detector.observe(4.0, BASELINE, active_transfer=True)
    assert second.triggered is True
    assert second.state == "active"
    assert second.low_seconds == 120
    assert second.baseline_mbps == BASELINE
    assert second.threshold_mbps == 5.0

    # The ongoing degradation never records a second event.
    third = detector.observe(3.0, BASELINE, active_transfer=True)
    assert third.triggered is False
    assert third.state == "active"


def test_threshold_is_inclusive() -> None:
    detector = _detector()
    detector.observe(5.0, BASELINE, active_transfer=True)
    evaluation = detector.observe(5.0, BASELINE, active_transfer=True)
    assert evaluation.triggered is True


def test_brief_dip_resets_and_does_not_trigger() -> None:
    detector = _detector()
    detector.observe(4.0, BASELINE, active_transfer=True)
    recovered_speed = detector.observe(12.0, BASELINE, active_transfer=True)
    assert recovered_speed.low_seconds == 0
    evaluation = detector.observe(4.0, BASELINE, active_transfer=True)
    assert evaluation.triggered is False
    assert evaluation.low_seconds == 60


def test_idle_periods_are_not_drops() -> None:
    detector = _detector()
    for _ in range(5):
        evaluation = detector.observe(0.0, BASELINE, active_transfer=False)
        assert evaluation.triggered is False
        assert evaluation.low_seconds == 0
        assert evaluation.state == "idle"


def test_sparse_traffic_resets_continuous_transfer_requirement() -> None:
    detector = _detector()
    detector.observe(4.0, BASELINE, active_transfer=True)
    detector.observe(4.0, BASELINE, active_transfer=False)
    evaluation = detector.observe(4.0, BASELINE, active_transfer=True)
    assert evaluation.triggered is False
    assert evaluation.low_seconds == 60


def test_recovery_is_required_before_a_new_event() -> None:
    detector = _detector()
    detector.observe(4.0, BASELINE, active_transfer=True)
    assert detector.observe(4.0, BASELINE, active_transfer=True).triggered is True
    assert detector.is_active is True

    recovered = detector.observe(12.0, BASELINE, active_transfer=True)
    assert recovered.recovered is True
    assert recovered.state == "recovered"
    assert detector.is_active is False

    detector.observe(4.0, BASELINE, active_transfer=True)
    second = detector.observe(4.0, BASELINE, active_transfer=True)
    assert second.triggered is True


def test_missing_baseline_never_triggers() -> None:
    detector = _detector()
    evaluation = detector.observe(0.1, None, active_transfer=True)
    assert evaluation.triggered is False
    assert evaluation.state == "idle"
    evaluation = detector.observe(0.1, 0.0, active_transfer=True)
    assert evaluation.triggered is False


def test_configurable_percentage_and_duration() -> None:
    detector = _detector(threshold_percent=30, duration_seconds=60)
    evaluation = detector.observe(4.0, BASELINE, active_transfer=True)
    assert evaluation.triggered is False  # 4 Mbps is above 30% of 10 Mbps
    evaluation = detector.observe(2.5, BASELINE, active_transfer=True)
    assert evaluation.triggered is True

    detector.configure(50, 120)
    assert detector.threshold_percent == 50
    assert detector.duration_seconds == 120


def test_invalid_configuration_and_reset() -> None:
    with pytest.raises(ValueError):
        SpeedDropDetector("down", threshold_percent=0)
    with pytest.raises(ValueError):
        SpeedDropDetector("down", threshold_percent=101)
    with pytest.raises(ValueError):
        SpeedDropDetector("down", duration_seconds=0)
    with pytest.raises(ValueError):
        SpeedDropDetector("sideways")

    detector = _detector()
    detector.observe(4.0, BASELINE, active_transfer=True)
    detector.observe(4.0, BASELINE, active_transfer=True)
    detector.reset()
    assert detector.is_active is False
    assert detector.observe(4.0, BASELINE, active_transfer=True).low_seconds == 60


def test_activate_restores_an_ongoing_event() -> None:
    detector = _detector()
    detector.activate()
    assert detector.is_active is True
    evaluation = detector.observe(12.0, BASELINE, active_transfer=True)
    assert evaluation.recovered is True
