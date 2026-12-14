"""Measurement delta and rolling-window tests (T031)."""

from __future__ import annotations

import pytest

from mobile_data_monitor.domain.measurement import (
    MeasurementTracker,
    RollingAverage,
    elapsed_seconds,
    is_discontinuity,
)


def test_first_update_computes_delta_and_elapsed_rate() -> None:
    tracker = MeasurementTracker()
    tracker.start(1_000, 2_000, 0.0)
    update = tracker.update(1_001_000, 2_000_000, 1.0)

    assert update.elapsed_seconds == 1.0
    assert update.rx_delta_bytes == 1_000_000
    assert update.tx_delta_bytes == 1_998_000
    assert update.rx_bytes_total == 1_000_000
    assert update.tx_bytes_total == 1_998_000
    assert update.instant_down_mbps == pytest.approx(8.0)
    assert update.instant_up_mbps == pytest.approx(15.984)
    assert update.down_mbps == pytest.approx(8.0)
    assert update.up_mbps == pytest.approx(15.984)


def test_three_sample_display_window_averages_recent_rates() -> None:
    tracker = MeasurementTracker(display_window=3)
    tracker.start(0, 0, 0.0)
    tracker.update(1_250_000, 0, 1.0)  # 10 Mbps
    tracker.update(2_500_000, 0, 2.0)  # 10 Mbps
    update = tracker.update(2_500_000, 0, 3.0)  # 0 Mbps

    assert update.instant_down_mbps == 0.0
    assert update.down_mbps == pytest.approx((10.0 + 10.0 + 0.0) / 3)
    assert update.rx_bytes_total == 2_500_000


def test_sixty_sample_evaluation_window_rolls_forward() -> None:
    tracker = MeasurementTracker(evaluation_window=60)
    tracker.start(0, 0, 0.0)
    for second in range(1, 61):
        update = tracker.update(second * 125_000, 0, float(second))  # 1 Mbps each
    assert update.eval_down_mbps == pytest.approx(1.0)

    update = tracker.update(60 * 125_000 + 250_000, 0, 61.0)  # 2 Mbps
    assert update.eval_down_mbps == pytest.approx((59 * 1.0 + 2.0) / 60)


def test_idle_samples_are_excluded_from_evaluation_window() -> None:
    tracker = MeasurementTracker(evaluation_window=60)
    tracker.start(0, 0, 0.0)
    for second in range(1, 61):
        update = tracker.update(second * 125_000, 0, float(second))
    assert update.eval_down_mbps == pytest.approx(1.0)

    for second in range(61, 91):
        update = tracker.update(60 * 125_000, 0, float(second))

    assert update.instant_down_mbps == 0.0
    assert update.down_mbps == 0.0
    assert update.eval_down_mbps == pytest.approx(1.0)


def test_zero_traffic_produces_zero_speed_without_negative_totals() -> None:
    tracker = MeasurementTracker()
    tracker.start(100, 200, 0.0)
    update = tracker.update(100, 200, 1.0)
    assert update.rx_delta_bytes == 0
    assert update.tx_delta_bytes == 0
    assert update.instant_down_mbps == 0.0
    assert update.down_mbps == 0.0
    assert update.rx_bytes_total == 0
    assert update.tx_bytes_total == 0


def test_elapsed_time_helpers() -> None:
    assert elapsed_seconds(10.0, 14.5) == 4.5
    assert elapsed_seconds(10.0, 9.0) == 0.0
    assert is_discontinuity(0.0, 5.0) is False
    assert is_discontinuity(0.0, 5.01) is True


def test_rolling_average_clears_and_rejects_invalid_size() -> None:
    window = RollingAverage(2)
    window.add(2.0)
    window.add(4.0)
    assert window.average() == 3.0
    window.add(6.0)
    assert window.average() == 5.0
    window.clear()
    assert window.average() == 0.0
    with pytest.raises(ValueError):
        RollingAverage(0)


def test_start_is_required_before_update_and_values_are_validated() -> None:
    tracker = MeasurementTracker()
    with pytest.raises(RuntimeError):
        tracker.update(1, 1, 1.0)
    with pytest.raises(ValueError):
        tracker.start(-1, 0, 0.0)
