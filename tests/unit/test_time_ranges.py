"""Unit tests for local date/time range parsing and UTC boundaries."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from mobile_data_monitor.domain.periods import DateTimeRange, parse_local_datetime

TZ = ZoneInfo("America/New_York")


def test_parse_local_datetime_accepts_documented_formats() -> None:
    expected = datetime(2026, 12, 14, 10, 30, tzinfo=TZ)
    assert parse_local_datetime("2026-12-14 10:30", TZ) == expected
    assert parse_local_datetime("2026-12-14T10:30", TZ) == expected
    assert parse_local_datetime("2026-12-14 10:30:00", TZ) == expected
    assert parse_local_datetime(" 2026-12-14 10:30 ", TZ) == expected
    assert parse_local_datetime("2026-12-14", TZ) == datetime(
        2026, 12, 14, 0, 0, tzinfo=TZ
    )
    assert parse_local_datetime("2026-12-14", TZ, end_of_day=True) == datetime(
        2026, 12, 14, 23, 59, 59, tzinfo=TZ
    )
    assert parse_local_datetime("", TZ) is None
    assert parse_local_datetime("   ", TZ) is None


def test_parse_local_datetime_converts_explicit_offsets() -> None:
    # 16:30 UTC is 11:30 in New York (EST).
    parsed = parse_local_datetime("2026-12-14T16:30:00+00:00", TZ)
    assert parsed == datetime(2026, 12, 14, 11, 30, tzinfo=TZ)
    with pytest.raises(ValueError):
        parse_local_datetime("14/12/2026 10:30", TZ)


def test_range_converts_local_boundaries_to_utc_and_end_is_inclusive() -> None:
    selected = DateTimeRange(
        datetime(2026, 12, 14, 10, 0),
        datetime(2026, 12, 14, 12, 0),
        TZ,
    )
    assert selected.start_utc_iso == "2026-12-14T15:00:00Z"
    # The last included second is 16:59:59, so the exclusive end is 17:00:00.
    assert selected.end_utc_iso == "2026-12-14T17:00:01Z"
    assert selected.contains("2026-12-14T15:00:00Z") is True
    assert selected.contains("2026-12-14T16:59:59Z") is True
    # The end instant is inclusive; the SQL window ends one second later.
    assert selected.contains("2026-12-14T17:00:00Z") is True
    assert selected.contains("2026-12-14T17:00:01Z") is False
    assert selected.contains("2026-12-14T14:59:59Z") is False
    assert "10:00" in selected.label
    assert "12:00" in selected.label


def test_open_ended_ranges_and_validation() -> None:
    from_only = DateTimeRange(start=datetime(2026, 12, 14, 10, 0), tz=TZ)
    assert from_only.start_utc_iso == "2026-12-14T15:00:00Z"
    assert from_only.end_utc_iso is None
    assert from_only.contains("2030-01-01T00:00:00Z") is True

    to_only = DateTimeRange(end=datetime(2026, 12, 14, 10, 0), tz=TZ)
    assert to_only.start_utc_iso is None
    assert to_only.contains("2020-01-01T00:00:00Z") is True
    assert to_only.contains("2026-12-14T16:00:00Z") is False

    assert DateTimeRange(tz=TZ).is_empty is True
    with pytest.raises(ValueError):
        DateTimeRange(
            datetime(2026, 12, 14, 12, 0), datetime(2026, 12, 14, 10, 0), TZ
        )
    with pytest.raises(ValueError):
        DateTimeRange(start="2026-12-14 10:00", tz=TZ)


def test_range_handles_daylight_saving_offsets() -> None:
    # December is EST (UTC-5), July is EDT (UTC-4).
    winter = DateTimeRange(datetime(2026, 12, 14, 10, 0), tz=TZ)
    summer = DateTimeRange(datetime(2026, 7, 14, 10, 0), tz=TZ)
    assert winter.start_utc_iso == "2026-12-14T15:00:00Z"
    assert summer.start_utc_iso == "2026-07-14T14:00:00Z"
