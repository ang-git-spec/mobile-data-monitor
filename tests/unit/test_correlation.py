"""US9 unit tests: correlation range/median and the cycle boundary algorithm."""

from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo

import pytest

from mobile_data_monitor.domain.correlation import (
    MIN_CORRELATION_EVENTS,
    clamped_cycle_day,
    correlate_drop_usage,
    cycle_boundary,
    cycle_start_local,
    cycle_start_utc,
    days_in_month,
    next_cycle_boundary,
)

TZ = ZoneInfo("America/New_York")


def test_fewer_than_three_events_produces_no_estimate() -> None:
    for values in ([], [5_000_000_000], [5_000_000_000, 6_000_000_000]):
        estimate = correlate_drop_usage(values)
        assert estimate.sample_count == len(values)
        assert estimate.has_estimate is False
        assert estimate.minimum_usage_bytes is None
        assert estimate.maximum_usage_bytes is None
        assert estimate.median_usage_bytes is None
        assert "Insufficient data" in estimate.label
        assert "at least 3" in estimate.label
        assert "GB" not in estimate.label


def test_three_or_more_events_produce_range_median_and_labeled_estimate() -> None:
    estimate = correlate_drop_usage(
        [6_000_000_000, 5_000_000_000, 7_000_000_000]
    )
    assert estimate.sample_count == 3
    assert estimate.has_estimate is True
    assert estimate.minimum_usage_bytes == 5_000_000_000
    assert estimate.maximum_usage_bytes == 7_000_000_000
    assert estimate.median_usage_bytes == 6_000_000_000
    assert "Estimated threshold range derived from observations" in estimate.label
    assert "5.000 GB" in estimate.label
    assert "7.000 GB" in estimate.label
    assert "median 6.000 GB" in estimate.label
    assert "estimate, not a confirmed limit" in estimate.label


def test_even_counts_use_the_average_median_and_custom_minimum() -> None:
    estimate = correlate_drop_usage([100, 200, 300, 400])
    assert estimate.median_usage_bytes == 250
    two = correlate_drop_usage([100, 400], minimum_events=2)
    assert two.has_estimate is True
    assert two.median_usage_bytes == 250
    with pytest.raises(ValueError):
        correlate_drop_usage([1, 2], minimum_events=0)


def test_boundary_defaults_to_first_of_the_current_month() -> None:
    boundary = cycle_boundary(1, date(2026, 1, 1), date(2026, 12, 14))
    assert boundary == date(2026, 12, 1)
    assert cycle_boundary(1, date(2026, 1, 1), date(2026, 1, 1)) == date(2026, 1, 1)


def test_boundary_searches_the_previous_month_when_needed() -> None:
    # Day 15 is after Dec 14, so the current cycle began on Nov 15.
    assert cycle_boundary(15, date(2026, 1, 1), date(2026, 12, 14)) == date(
        2026, 11, 15
    )
    assert cycle_boundary(15, date(2026, 1, 1), date(2026, 12, 15)) == date(
        2026, 12, 15
    )
    # Year rollover.
    assert cycle_boundary(20, date(2020, 1, 1), date(2027, 1, 10)) == date(
        2026, 12, 20
    )


def test_boundary_clamps_to_short_months() -> None:
    assert days_in_month(2026, 2) == 28
    assert days_in_month(2028, 2) == 29
    assert clamped_cycle_day(2026, 4, 31) == 30
    assert clamped_cycle_day(2026, 2, 31) == 28
    assert clamped_cycle_day(2028, 2, 31) == 29

    # April has 30 days: on April 29 the boundary is still March 31.
    assert cycle_boundary(31, date(2026, 1, 1), date(2026, 4, 29)) == date(
        2026, 3, 31
    )
    assert cycle_boundary(31, date(2026, 1, 1), date(2026, 4, 30)) == date(
        2026, 4, 30
    )
    assert cycle_boundary(31, date(2026, 1, 1), date(2026, 2, 27)) == date(
        2026, 1, 31
    )
    assert cycle_boundary(31, date(2026, 1, 1), date(2026, 2, 28)) == date(
        2026, 2, 28
    )
    assert cycle_boundary(31, date(2028, 1, 1), date(2028, 2, 29)) == date(
        2028, 2, 29
    )


def test_boundary_never_precedes_the_anchor_date() -> None:
    assert cycle_boundary(31, date(2026, 4, 10), date(2026, 4, 15)) == date(
        2026, 4, 10
    )
    assert cycle_boundary(1, date(2026, 12, 20), date(2026, 12, 21)) == date(
        2026, 12, 20
    )


def test_next_boundary_is_strictly_after_today() -> None:
    assert next_cycle_boundary(15, date(2026, 1, 1), date(2026, 12, 14)) == date(
        2026, 12, 15
    )
    assert next_cycle_boundary(15, date(2026, 1, 1), date(2026, 12, 15)) == date(
        2027, 1, 15
    )


def test_local_and_utc_boundaries_follow_the_timezone() -> None:
    start = cycle_start_local(1, date(2026, 1, 1), date(2026, 12, 14), TZ)
    assert start.date() == date(2026, 12, 1)
    assert start.hour == 0
    assert cycle_start_utc(1, date(2026, 1, 1), date(2026, 12, 14), TZ).isoformat() == (
        "2026-12-01T05:00:00+00:00"
    )


def test_invalid_inputs_are_rejected() -> None:
    for day in (0, 32, -1):
        with pytest.raises(ValueError):
            cycle_boundary(day, date(2026, 1, 1), date(2026, 12, 14))
    with pytest.raises(ValueError):
        cycle_boundary(1, "2026-01-01", date(2026, 12, 14))
    assert MIN_CORRELATION_EVENTS == 3
