"""Counter reset, wrap, and discontinuity tests (T032)."""

from __future__ import annotations

import pytest

from mobile_data_monitor.domain.measurement import MeasurementTracker


def test_counter_reset_adds_nothing_and_rebases() -> None:
    tracker = MeasurementTracker()
    tracker.start(5_000_000, 3_000_000, 0.0)
    tracker.update(5_500_000, 3_500_000, 1.0)

    reset = tracker.update(1_000, 2_000, 2.0)
    assert reset.counter_reset is True
    assert reset.gap_kind == "counter_reset"
    assert reset.rx_delta_bytes == 0
    assert reset.tx_delta_bytes == 0
    assert reset.instant_down_mbps == 0.0
    assert reset.instant_up_mbps == 0.0
    assert reset.rx_bytes_total == 500_000
    assert reset.tx_bytes_total == 500_000
    assert tracker.counter_reset_count == 1

    resumed = tracker.update(101_000, 202_000, 3.0)
    assert resumed.counter_reset is False
    assert resumed.rx_delta_bytes == 100_000
    assert resumed.tx_delta_bytes == 200_000
    assert resumed.rx_bytes_total == 600_000
    assert resumed.tx_bytes_total == 700_000


def test_reset_in_one_direction_resets_the_sample_without_lowering_totals() -> None:
    tracker = MeasurementTracker()
    tracker.start(100, 100, 0.0)
    update = tracker.update(200, 50, 1.0)

    assert update.counter_reset is True
    assert update.rx_delta_bytes == 0
    assert update.tx_delta_bytes == 0
    assert update.rx_bytes_total == 0
    assert update.tx_bytes_total == 0


def test_counter_wrap_is_treated_as_a_reset() -> None:
    tracker = MeasurementTracker()
    tracker.start(2**64 - 10, 2**64 - 5, 0.0)
    update = tracker.update(10, 5, 1.0)
    assert update.counter_reset is True
    assert update.rx_delta_bytes == 0
    assert update.tx_delta_bytes == 0
    assert update.rx_bytes_total == 0


def test_long_interval_is_a_suspend_discontinuity_without_fabricated_bytes() -> None:
    tracker = MeasurementTracker(discontinuity_seconds=5.0)
    tracker.start(0, 0, 0.0)
    update = tracker.update(1_000_000, 2_000_000, 6.0)

    assert update.discontinuity is True
    assert update.gap_kind == "suspend"
    assert update.elapsed_seconds == 6.0
    assert update.rx_delta_bytes == 0
    assert update.tx_delta_bytes == 0
    assert update.rx_bytes_total == 0
    assert update.tx_bytes_total == 0
    assert tracker.discontinuity_count == 1

    resumed = tracker.update(1_100_000, 2_200_000, 7.0)
    assert resumed.discontinuity is False
    assert resumed.rx_delta_bytes == 100_000
    assert resumed.tx_delta_bytes == 200_000


def test_reset_and_suspend_clear_rate_windows() -> None:
    tracker = MeasurementTracker(display_window=3)
    tracker.start(0, 0, 0.0)
    tracker.update(1_000_000, 0, 1.0)
    assert tracker.update(1_000_000, 0, 2.0).down_mbps > 0

    tracker.update(500_000, 0, 3.0)  # reset
    assert tracker.update(600_000, 0, 4.0).down_mbps == pytest.approx(0.8 / 3)

    tracker.update(600_000, 0, 12.0)  # suspend
    assert tracker.update(700_000, 0, 13.0).down_mbps == pytest.approx(0.8)


def test_invalid_reads_are_rejected() -> None:
    tracker = MeasurementTracker()
    tracker.start(0, 0, 0.0)
    with pytest.raises(ValueError):
        tracker.update(-1, 0, 1.0)
    with pytest.raises(ValueError):
        tracker.update(0, -1, 1.0)
