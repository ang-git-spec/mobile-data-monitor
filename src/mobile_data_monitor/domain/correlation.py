"""Pure FUP correlation math and the monthly usage-cycle boundary.

The estimate is derived only from observed suspected drops. It never needs the
carrier's limit, and it is never presented as a confirmed threshold.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from statistics import median

from .units import (
    DEFAULT_VOLUME_UNIT,
    format_volume,
    normalize_volume_unit,
    resolve_timezone,
)

MIN_CORRELATION_EVENTS = 3
VALID_CYCLE_DAYS = range(1, 32)


def validate_cycle_day(start_day: int) -> int:
    """Return a valid cycle start day from 1 to 31."""
    if (
        not isinstance(start_day, int)
        or isinstance(start_day, bool)
        or start_day not in VALID_CYCLE_DAYS
    ):
        raise ValueError("start_day must be an integer from 1 to 31")
    return start_day


def days_in_month(year: int, month: int) -> int:
    """Return the length of a calendar month."""
    return calendar.monthrange(year, month)[1]


def clamped_cycle_day(year: int, month: int, start_day: int) -> int:
    """Clamp the configured start day to the last day of a shorter month."""
    validate_cycle_day(start_day)
    return min(start_day, days_in_month(year, month))


def cycle_boundary(start_day: int, anchor_date: date, today: date) -> date:
    """Return the most recent cycle start on or before ``today``.

    Starting with today's month, the boundary is the date whose day equals the
    clamped start day; if that date is after today, the previous month is used.
    It is never before ``anchor_date``.
    """
    validate_cycle_day(start_day)
    if not isinstance(anchor_date, date) or not isinstance(today, date):
        raise ValueError("anchor_date and today must be dates")
    year, month = today.year, today.month
    candidate = today
    for _ in range(24):
        candidate = date(year, month, clamped_cycle_day(year, month, start_day))
        if candidate <= today:
            break
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return max(candidate, anchor_date)


def cycle_start_local(
    start_day: int, anchor_date: date, today: date, tz: tzinfo | str | None = None
) -> datetime:
    """Return the cycle start as a local-midnight aware datetime."""
    zone = resolve_timezone(tz)
    boundary = cycle_boundary(start_day, anchor_date, today)
    return datetime.combine(boundary, time.min, tzinfo=zone)


def cycle_start_utc(
    start_day: int, anchor_date: date, today: date, tz: tzinfo | str | None = None
) -> datetime:
    """Return the cycle start converted to UTC for sample comparisons."""
    from datetime import timezone

    return cycle_start_local(start_day, anchor_date, today, tz).astimezone(
        timezone.utc
    )


@dataclass(frozen=True)
class CorrelationEstimate:
    """Observed usage range and median across suspected drop events."""

    sample_count: int
    minimum_usage_bytes: int | None = None
    maximum_usage_bytes: int | None = None
    median_usage_bytes: int | None = None
    minimum_events: int = MIN_CORRELATION_EVENTS
    volume_unit: str = DEFAULT_VOLUME_UNIT

    @property
    def has_estimate(self) -> bool:
        """Return True only when enough events support an estimate."""
        return (
            self.sample_count >= self.minimum_events
            and self.minimum_usage_bytes is not None
            and self.maximum_usage_bytes is not None
            and self.median_usage_bytes is not None
        )

    @property
    def label(self) -> str:
        """Return the explicitly labeled estimate or insufficient-data text."""
        if not self.has_estimate:
            remaining = max(0, self.minimum_events - self.sample_count)
            return (
                "Insufficient data for an estimate: "
                f"{self.sample_count} suspected drop event(s) recorded; "
                f"at least {self.minimum_events} are required"
                + (f" ({remaining} more needed)." if remaining else ".")
            )
        return (
            "Estimated threshold range derived from observations: "
            f"{format_volume(self.minimum_usage_bytes, self.volume_unit)} – "
            f"{format_volume(self.maximum_usage_bytes, self.volume_unit)} "
            f"(median {format_volume(self.median_usage_bytes, self.volume_unit)}, "
            f"{self.sample_count} events). "
            "This is an estimate, not a confirmed limit."
        )


def correlate_drop_usage(
    usage_values,
    minimum_events: int = MIN_CORRELATION_EVENTS,
    volume_unit: str = DEFAULT_VOLUME_UNIT,
) -> CorrelationEstimate:
    """Return the min-max range, median, and count of drop usage values."""
    if minimum_events <= 0:
        raise ValueError("minimum_events must be positive")
    unit = normalize_volume_unit(volume_unit)
    values = sorted(int(value) for value in usage_values)
    if len(values) < minimum_events:
        return CorrelationEstimate(
            sample_count=len(values),
            minimum_events=minimum_events,
            volume_unit=unit,
        )
    return CorrelationEstimate(
        sample_count=len(values),
        minimum_usage_bytes=values[0],
        maximum_usage_bytes=values[-1],
        median_usage_bytes=int(round(median(values))),
        minimum_events=minimum_events,
        volume_unit=unit,
    )


def next_cycle_boundary(
    start_day: int, anchor_date: date, today: date
) -> date:
    """Return the first cycle boundary strictly after ``today``."""
    validate_cycle_day(start_day)
    if anchor_date > today:
        return anchor_date
    year, month = today.year, today.month
    for _ in range(24):
        candidate = date(year, month, clamped_cycle_day(year, month, start_day))
        if candidate > today:
            return candidate
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    raise ValueError("could not find the next cycle boundary")  # pragma: no cover


__all__ = [
    "MIN_CORRELATION_EVENTS",
    "VALID_CYCLE_DAYS",
    "CorrelationEstimate",
    "validate_cycle_day",
    "days_in_month",
    "clamped_cycle_day",
    "cycle_boundary",
    "cycle_start_local",
    "cycle_start_utc",
    "next_cycle_boundary",
    "correlate_drop_usage",
]
