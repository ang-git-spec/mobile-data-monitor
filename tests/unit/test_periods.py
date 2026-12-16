"""Unit tests for local day/week/month period keys, boundaries, and navigation."""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from mobile_data_monitor.domain.periods import (
    Period,
    current_period,
    period_for,
    period_from_local_date,
)
from mobile_data_monitor.domain.units import (
    format_local_iso,
    local_day_bounds,
    local_month_bounds,
    local_week_bounds,
    resolve_timezone,
)

TZ = ZoneInfo("America/New_York")


def _utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0):
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def test_day_period_key_bounds_and_navigation() -> None:
    period = Period("day", date(2026, 12, 14), TZ)
    assert period.key == "day:2026-12-14"
    assert period.start_utc == _utc(2026, 12, 14, 5, 0)
    assert period.end_utc == _utc(2026, 12, 15, 5, 0)
    assert period.start_utc_iso == "2026-12-14T05:00:00Z"
    assert period.end_utc_iso == "2026-12-15T05:00:00Z"
    assert period.previous().key == "day:2026-12-13"
    assert period.next().key == "day:2026-12-15"
    assert period.previous().next() == period
    assert "2026" in period.label


def test_week_normalizes_to_monday_and_uses_iso_week_key() -> None:
    # 2026-12-16 is a Wednesday in ISO week 51; Monday is 2026-12-14.
    period = Period("week", date(2026, 12, 16), TZ)
    assert period.start == date(2026, 12, 14)
    assert period.key == "week:2026-W51"
    assert period.start_utc == _utc(2026, 12, 14, 5, 0)
    assert period.end_utc == _utc(2026, 12, 21, 5, 0)
    assert period.previous().key == "week:2026-W50"
    assert period.previous().start == date(2026, 12, 7)
    assert period.next().key == "week:2026-W52"


def test_month_period_key_bounds_and_year_rollover() -> None:
    period = Period("month", date(2026, 12, 19), TZ)
    assert period.start == date(2026, 12, 1)
    assert period.key == "month:2026-12"
    assert period.start_utc == _utc(2026, 12, 1, 5, 0)
    assert period.end_utc == _utc(2027, 1, 1, 5, 0)
    assert period.next().key == "month:2027-01"
    assert Period("month", date(2027, 1, 1), TZ).previous().key == "month:2026-12"


def test_period_keys_round_trip_and_reject_invalid_values() -> None:
    for period in (
        Period("day", date(2026, 12, 14), TZ),
        Period("week", date(2026, 12, 14), TZ),
        Period("month", date(2026, 12, 1), TZ),
    ):
        assert Period.from_key(period.key, TZ) == period

    assert Period.from_key("week:2025-W01", TZ).start == date(2024, 12, 30)
    for key in ("day:not-a-date", "week:2026-51", "month:2026-13", "year:2026", "bad"):
        with pytest.raises(ValueError):
            Period.from_key(key, TZ)
    with pytest.raises(ValueError):
        Period("quarter", date(2026, 12, 14), TZ)


def test_contains_is_half_open_in_local_boundaries() -> None:
    period = Period("day", date(2026, 12, 14), TZ)
    assert period.contains("2026-12-14T05:00:00Z") is True
    assert period.contains("2026-12-15T04:59:59Z") is True
    assert period.contains("2026-12-15T05:00:00Z") is False
    assert period.contains("2026-12-14T04:59:59Z") is False


def test_period_for_uses_local_calendar_date_across_utc_midnight() -> None:
    # 04:30Z is 23:30 local on Dec 13 in New York (EST, UTC-5).
    midnight_session = period_for("2026-12-14T04:30:00Z", "day", TZ)
    assert midnight_session.key == "day:2026-12-13"
    after_local_midnight = period_for("2026-12-14T05:00:00Z", "day", TZ)
    assert after_local_midnight.key == "day:2026-12-14"
    assert period_for("2026-12-14T04:30:00Z", "week", TZ).key == "week:2026-W50"
    assert period_for("2026-12-14T05:00:00Z", "week", TZ).key == "week:2026-W51"


def test_current_period_and_local_date_helper() -> None:
    now = datetime(2026, 12, 14, 3, 30, tzinfo=timezone.utc)
    assert current_period("day", TZ, now=now).key == "day:2026-12-13"
    assert current_period("day", TZ, now=now).previous().key == "day:2026-12-12"
    assert period_from_local_date("month", date(2026, 12, 14), TZ).key == "month:2026-12"
    assert Period.from_key("month:2026-12", "America/New_York").tz == TZ


def test_timezone_resolution_and_boundary_helpers() -> None:
    assert resolve_timezone(TZ) is TZ
    assert resolve_timezone("America/New_York") == TZ
    with pytest.raises(ValueError):
        resolve_timezone("Not/AZone")

    day_start, day_end = local_day_bounds(date(2026, 12, 14), TZ)
    assert (day_start, day_end) == (
        _utc(2026, 12, 14, 5, 0),
        _utc(2026, 12, 15, 5, 0),
    )
    week_start, week_end = local_week_bounds(date(2026, 12, 16), TZ)
    assert (week_start, week_end) == (
        _utc(2026, 12, 14, 5, 0),
        _utc(2026, 12, 21, 5, 0),
    )
    month_start, month_end = local_month_bounds(date(2026, 12, 19), TZ)
    assert (month_start, month_end) == (
        _utc(2026, 12, 1, 5, 0),
        _utc(2027, 1, 1, 5, 0),
    )
    assert format_local_iso("2026-12-14T16:00:00Z", TZ) == "2026-12-14T11:00:00-05:00"
