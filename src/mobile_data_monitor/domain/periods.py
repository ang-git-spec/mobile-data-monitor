"""Local day/week/month period model and navigation helpers.

Periods are local calendar periods. Weeks follow ISO 8601 and always start on Monday.
Boundaries are resolved with ``zoneinfo`` through :mod:`mobile_data_monitor.domain.units`
and converted to UTC for database comparisons.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone, tzinfo

from .units import (
    local_timezone,
    parse_utc,
    period_bounds,
    resolve_timezone,
    to_local,
)

PERIOD_KINDS: tuple[str, ...] = ("day", "week", "month")
PERIOD_KIND_LABELS = {"day": "Day", "week": "Week", "month": "Month"}

_WEEK_KEY_RE = re.compile(r"^(?P<year>\d{4})-W(?P<week>\d{2})$")


def normalize_period_start(kind: str, day: date) -> date:
    """Return the canonical local start date for a period kind."""
    if kind == "day":
        return day
    if kind == "week":
        return day - timedelta(days=day.isoweekday() - 1)
    if kind == "month":
        return day.replace(day=1)
    raise ValueError(f"kind must be 'day', 'week', or 'month', got {kind!r}")


def _shift_month(day: date, delta: int) -> date:
    index = (day.year * 12 + (day.month - 1)) + delta
    year, month_index = divmod(index, 12)
    return date(year, month_index + 1, 1)


@dataclass(frozen=True)
class Period:
    """One local calendar day, ISO week, or month."""

    kind: str
    start: date
    tz: tzinfo = field(default_factory=local_timezone, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.kind not in PERIOD_KINDS:
            raise ValueError(
                f"kind must be one of {PERIOD_KINDS}, got {self.kind!r}"
            )
        if not isinstance(self.start, date) or isinstance(self.start, datetime):
            raise ValueError("start must be a date")
        object.__setattr__(self, "tz", resolve_timezone(self.tz))
        object.__setattr__(
            self, "start", normalize_period_start(self.kind, self.start)
        )

    # -- identity and labels ------------------------------------------

    @property
    def key(self) -> str:
        """Return the stable period key used in exports and alert events."""
        if self.kind == "day":
            return f"day:{self.start.isoformat()}"
        if self.kind == "week":
            iso = self.start.isocalendar()
            return f"week:{iso.year:04d}-W{iso.week:02d}"
        return f"month:{self.start:%Y-%m}"

    @property
    def label(self) -> str:
        """Return a human-readable label for the selected period."""
        if self.kind == "day":
            return self.start.strftime("%A, %d %B %Y")
        if self.kind == "week":
            iso = self.start.isocalendar()
            inclusive_end = self.start + timedelta(days=6)
            return (
                f"Week {iso.week:02d} · {self.start:%d %b} – "
                f"{inclusive_end:%d %b %Y}"
            )
        return self.start.strftime("%B %Y")

    # -- boundaries ----------------------------------------------------

    @property
    def end(self) -> date:
        """Return the exclusive local end date."""
        if self.kind == "day":
            return self.start + timedelta(days=1)
        if self.kind == "week":
            return self.start + timedelta(days=7)
        return _shift_month(self.start, 1)

    @property
    def start_utc(self) -> datetime:
        """Return the inclusive UTC start instant."""
        start, _end = period_bounds(self.kind, self.start, self.tz)
        return start

    @property
    def end_utc(self) -> datetime:
        """Return the exclusive UTC end instant."""
        _start, end = period_bounds(self.kind, self.start, self.tz)
        return end

    @property
    def start_utc_iso(self) -> str:
        """Return the inclusive UTC start as an ISO string ending in ``Z``."""
        return _format_utc_seconds(self.start_utc)

    @property
    def end_utc_iso(self) -> str:
        """Return the exclusive UTC end as an ISO string ending in ``Z``."""
        return _format_utc_seconds(self.end_utc)

    def contains(self, timestamp: str | datetime) -> bool:
        """Return True when a timestamp falls inside ``[start_utc, end_utc)``."""
        if isinstance(timestamp, str):
            instant = parse_utc(timestamp)
        else:
            instant = timestamp
            if instant.tzinfo is None:
                instant = instant.replace(tzinfo=timezone.utc)
            instant = instant.astimezone(timezone.utc)
        return self.start_utc <= instant < self.end_utc

    # -- navigation ----------------------------------------------------

    def previous(self) -> "Period":
        """Return the immediately preceding period of the same kind."""
        if self.kind == "day":
            return Period("day", self.start - timedelta(days=1), self.tz)
        if self.kind == "week":
            return Period("week", self.start - timedelta(days=7), self.tz)
        return Period("month", _shift_month(self.start, -1), self.tz)

    def next(self) -> "Period":
        """Return the immediately following period of the same kind."""
        if self.kind == "day":
            return Period("day", self.start + timedelta(days=1), self.tz)
        if self.kind == "week":
            return Period("week", self.start + timedelta(days=7), self.tz)
        return Period("month", _shift_month(self.start, 1), self.tz)

    # -- parsing -------------------------------------------------------

    @classmethod
    def from_key(cls, key: str, tz: tzinfo | None = None) -> "Period":
        """Parse ``day:``, ``week:``, or ``month:`` period keys."""
        if not isinstance(key, str) or ":" not in key:
            raise ValueError(f"invalid period key: {key!r}")
        kind, raw = key.split(":", 1)
        zone = resolve_timezone(tz)
        if kind == "day":
            return cls("day", date.fromisoformat(raw), zone)
        if kind == "week":
            match = _WEEK_KEY_RE.match(raw)
            if not match:
                raise ValueError(f"invalid week period key: {key!r}")
            try:
                monday = date.fromisocalendar(
                    int(match.group("year")), int(match.group("week")), 1
                )
            except ValueError as exc:
                raise ValueError(f"invalid week period key: {key!r}") from exc
            return cls("week", monday, zone)
        if kind == "month":
            match = re.match(r"^(?P<year>\d{4})-(?P<month>\d{2})$", raw)
            if not match:
                raise ValueError(f"invalid month period key: {key!r}")
            return cls(
                "month",
                date(int(match.group("year")), int(match.group("month")), 1),
                zone,
            )
        raise ValueError(f"invalid period key: {key!r}")


def _format_utc_seconds(value: datetime) -> str:
    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def parse_local_datetime(
    value: str, tz: tzinfo | str | None = None, end_of_day: bool = False
) -> datetime | None:
    """Parse a local date or date-time entry.

    Accepts ``YYYY-MM-DD``, ``YYYY-MM-DD HH:MM[:SS]``, and the same with a ``T``
    separator. An explicit offset is converted to the requested zone. A date-only
    value means local midnight, or the last second of the day with ``end_of_day``.
    """
    zone = resolve_timezone(tz)
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return None
    normalized = text.replace("T", " ")
    day_only = len(normalized) == 10
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(
            f"invalid local date/time {value!r}; use YYYY-MM-DD HH:MM"
        ) from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(zone).replace(tzinfo=None)
    if day_only and end_of_day:
        parsed = parsed.replace(hour=23, minute=59, second=59)
    return parsed.replace(tzinfo=zone)


@dataclass(frozen=True)
class DateTimeRange:
    """A local date/time window with half-open UTC boundaries.

    ``start`` and ``end`` are inclusive local datetimes; either side may be open.
    Naive values are interpreted as wall-clock time in ``tz``.
    """

    start: datetime | None = None
    end: datetime | None = None
    tz: tzinfo = field(default_factory=local_timezone, compare=False, repr=False)

    def __post_init__(self) -> None:
        zone = resolve_timezone(self.tz)
        object.__setattr__(self, "tz", zone)
        for name in ("start", "end"):
            value = getattr(self, name)
            if value is None:
                continue
            if not isinstance(value, datetime):
                raise ValueError(f"{name} must be a datetime or None")
            if value.tzinfo is None:
                value = value.replace(tzinfo=zone)
            object.__setattr__(self, name, value)
        if (
            self.start is not None
            and self.end is not None
            and self.start > self.end
        ):
            raise ValueError("range start must not be after range end")

    @property
    def is_empty(self) -> bool:
        """Return True when neither side is constrained."""
        return self.start is None and self.end is None

    @property
    def start_utc(self) -> datetime | None:
        """Return the inclusive start in UTC, if set."""
        return self.start.astimezone(timezone.utc) if self.start else None

    @property
    def end_utc(self) -> datetime | None:
        """Return the inclusive end in UTC, if set."""
        return self.end.astimezone(timezone.utc) if self.end else None

    @property
    def start_utc_iso(self) -> str | None:
        """Return the inclusive start as an ISO UTC string, if set."""
        return _format_utc_seconds(self.start_utc) if self.start_utc else None

    @property
    def end_utc_iso(self) -> str | None:
        """Return the inclusive end plus one second as an ISO UTC string."""
        if self.end_utc is None:
            return None
        # Stored samples have second precision; make the user's end inclusive.
        return _format_utc_seconds(self.end_utc + timedelta(seconds=1))

    def contains(self, timestamp: str | datetime) -> bool:
        """Return True when a timestamp is inside the inclusive local window."""
        instant = parse_utc(timestamp) if isinstance(timestamp, str) else timestamp
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=timezone.utc)
        instant = instant.astimezone(timezone.utc)
        if self.start_utc is not None and instant < self.start_utc:
            return False
        if self.end_utc is not None and instant > self.end_utc:
            return False
        return True

    @property
    def label(self) -> str:
        """Return a short human-readable local description."""
        start = (
            self.start.strftime("%Y-%m-%d %H:%M") if self.start else "beginning"
        )
        end = self.end.strftime("%Y-%m-%d %H:%M") if self.end else "now"
        return f"{start} → {end}"


def period_from_local_date(
    kind: str, day: date, tz: tzinfo | str | None = None
) -> Period:
    """Create a period of ``kind`` containing a local calendar date."""
    return Period(kind, day, resolve_timezone(tz))


def period_for(
    timestamp: str | datetime, kind: str, tz: tzinfo | str | None = None
) -> Period:
    """Return the local period of ``kind`` containing a UTC timestamp."""
    zone = resolve_timezone(tz)
    local = to_local(timestamp, zone)
    return Period(kind, local.date(), zone)


def current_period(
    kind: str,
    tz: tzinfo | str | None = None,
    now: datetime | str | None = None,
) -> Period:
    """Return the current local period, optionally for an injected ``now``."""
    zone = resolve_timezone(tz)
    if now is None:
        instant: datetime | str = datetime.now(timezone.utc)
    else:
        instant = now
    return period_for(instant, kind, zone)


__all__ = [
    "PERIOD_KINDS",
    "PERIOD_KIND_LABELS",
    "Period",
    "DateTimeRange",
    "parse_local_datetime",
    "normalize_period_start",
    "period_for",
    "period_from_local_date",
    "current_period",
]
