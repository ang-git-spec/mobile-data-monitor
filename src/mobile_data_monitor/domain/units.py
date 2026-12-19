"""Unit conversion and human-readable formatting helpers.

Decimal GB (10^9 bytes) and decimal Mbps (10^6 bits per second) are used throughout the
specification, matching the units carriers and operating systems display.
"""

from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DECIMAL_GB_BYTES = 1_000_000_000
BITS_PER_BYTE = 8
DECIMAL_MBPS_BITS = 1_000_000

VOLUME_UNITS: tuple[str, ...] = ("GB", "MB", "KB")
SPEED_UNITS: tuple[str, ...] = ("Mbps", "Kbps")
DEFAULT_VOLUME_UNIT = "GB"
DEFAULT_SPEED_UNIT = "Mbps"
_VOLUME_DIVISORS = {"GB": 1_000_000_000, "MB": 1_000_000, "KB": 1_000}


def normalize_volume_unit(value: str | None) -> str:
    """Return a supported volume unit, defaulting to decimal GB."""
    if value is None:
        return DEFAULT_VOLUME_UNIT
    text = str(value).strip().upper()
    if text not in VOLUME_UNITS:
        raise ValueError(f"volume unit must be one of {VOLUME_UNITS}, got {value!r}")
    return text


def normalize_speed_unit(value: str | None) -> str:
    """Return a supported speed unit, defaulting to decimal Mbps."""
    if value is None:
        return DEFAULT_SPEED_UNIT
    text = str(value).strip()
    for unit in SPEED_UNITS:
        if text.lower() == unit.lower():
            return unit
    raise ValueError(f"speed unit must be one of {SPEED_UNITS}, got {value!r}")


def bytes_in_unit(byte_count: int, unit: str = DEFAULT_VOLUME_UNIT) -> float:
    """Convert bytes to the selected decimal unit (GB, MB, or KB)."""
    if byte_count < 0:
        raise ValueError("byte_count must be non-negative")
    return byte_count / _VOLUME_DIVISORS[normalize_volume_unit(unit)]


def unit_to_bytes(value: float, unit: str = DEFAULT_VOLUME_UNIT) -> int:
    """Convert a decimal-unit amount (GB, MB, or KB) back to whole bytes."""
    if value < 0:
        raise ValueError("value must be non-negative")
    return int(round(float(value) * _VOLUME_DIVISORS[normalize_volume_unit(unit)]))


def format_volume(byte_count: int, unit: str = DEFAULT_VOLUME_UNIT, decimals: int = 3) -> str:
    """Format bytes in the selected decimal unit with a unit label."""
    selected = normalize_volume_unit(unit)
    value = bytes_in_unit(byte_count, selected)
    return f"{value:.{decimals}f} {selected}"


def format_speed(
    mbps: float, unit: str = DEFAULT_SPEED_UNIT, decimals: int = 2
) -> str:
    """Format a decimal-Mbps speed in the selected speed unit."""
    if mbps < 0:
        raise ValueError("mbps must be non-negative")
    selected = normalize_speed_unit(unit)
    value = mbps if selected == "Mbps" else mbps * 1000
    return f"{value:.{decimals}f} {selected}"


def bytes_to_gb(byte_count: int) -> float:
    """Convert bytes to decimal gigabytes."""
    if byte_count < 0:
        raise ValueError("byte_count must be non-negative")
    return byte_count / DECIMAL_GB_BYTES


def gb_to_bytes(gigabytes: float) -> int:
    """Convert decimal gigabytes to whole bytes."""
    if gigabytes < 0:
        raise ValueError("gigabytes must be non-negative")
    return int(round(gigabytes * DECIMAL_GB_BYTES))


def bytes_per_second_to_mbps(bytes_per_second: float) -> float:
    """Convert bytes per second to decimal megabits per second."""
    if bytes_per_second < 0:
        raise ValueError("bytes_per_second must be non-negative")
    return (bytes_per_second * BITS_PER_BYTE) / DECIMAL_MBPS_BITS


def byte_delta_to_mbps(delta_bytes: int, elapsed_seconds: float) -> float:
    """Convert a byte delta over an elapsed interval to decimal Mbps."""
    if delta_bytes < 0:
        raise ValueError("delta_bytes must be non-negative")
    if elapsed_seconds <= 0:
        return 0.0
    return (delta_bytes * BITS_PER_BYTE) / elapsed_seconds / DECIMAL_MBPS_BITS


def format_gb(byte_count: int, decimals: int = 3) -> str:
    """Format bytes as a decimal-GB string with a unit label."""
    return f"{bytes_to_gb(byte_count):.{decimals}f} GB"


def format_mbps(mbps: float, decimals: int = 2) -> str:
    """Format a Mbps value with a unit label."""
    if mbps < 0:
        raise ValueError("mbps must be non-negative")
    return f"{mbps:.{decimals}f} Mbps"


def format_duration(seconds: int | float) -> str:
    """Format elapsed seconds as ``HH:MM:SS``; hours are not wrapped at 24."""
    if seconds < 0:
        raise ValueError("seconds must be non-negative")
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def parse_utc(value: str) -> datetime:
    """Parse an ISO 8601 UTC timestamp, accepting a trailing ``Z``."""
    if not isinstance(value, str) or not value:
        raise ValueError("timestamp must be a non-empty string")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def format_utc(value: datetime) -> str:
    """Format a datetime as an ISO 8601 UTC string ending in ``Z``."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def to_local(value: str | datetime, tz: timezone | None = None) -> datetime:
    """Convert a UTC timestamp or datetime to the requested local time zone."""
    parsed = parse_utc(value) if isinstance(value, str) else value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(tz)


def format_local_timestamp(
    value: str | datetime, tz: timezone | None = None, include_zone: bool = True
) -> str:
    """Format a UTC timestamp for display in local time."""
    local = to_local(value, tz)
    text = local.strftime("%Y-%m-%d %H:%M:%S")
    if include_zone:
        zone = local.tzname() or local.strftime("%z")
        text = f"{text} {zone}".rstrip()
    return text


def format_local_iso(value: str | datetime, tz: tzinfo | None = None) -> str:
    """Format a UTC timestamp as local ISO 8601 with a UTC offset."""
    return to_local(value, tz).isoformat(timespec="seconds")


def local_timezone() -> tzinfo:
    """Return the best available representation of the user's local time zone.

    ``datetime.now().astimezone().tzinfo`` is often a fixed offset, which would lose
    daylight-saving transitions. Prefer an IANA ``ZoneInfo`` resolved from the ``TZ``
    environment variable or the system time-zone files, then fall back to the fixed offset.
    """
    candidates: list[str] = []
    environment = os.environ.get("TZ")
    if environment:
        candidates.append(environment.lstrip(":"))

    for path in (Path("/etc/timezone"),):
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            candidates.append(text)

    try:
        target = Path("/etc/localtime").resolve()
        marker = "zoneinfo/"
        resolved = str(target)
        if marker in resolved:
            candidates.append(resolved.split(marker, 1)[1])
    except OSError:
        pass

    for name in candidates:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            continue
    return datetime.now().astimezone().tzinfo or timezone.utc


def resolve_timezone(value: str | tzinfo | None = None) -> tzinfo:
    """Resolve a time-zone name, ``tzinfo`` instance, or ``None`` to a usable zone."""
    if value is None:
        return local_timezone()
    if isinstance(value, str):
        try:
            return ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown time zone: {value!r}") from exc
    return value


def local_day_bounds(day: date, tz: tzinfo | None = None) -> tuple[datetime, datetime]:
    """Return the UTC half-open interval ``[start, end)`` for one local calendar day."""
    zone = resolve_timezone(tz)
    start_local = datetime.combine(day, time.min, tzinfo=zone)
    end_local = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone)
    return (
        start_local.astimezone(timezone.utc),
        end_local.astimezone(timezone.utc),
    )


def local_week_bounds(day: date, tz: tzinfo | None = None) -> tuple[datetime, datetime]:
    """Return the UTC half-open interval for the ISO week containing ``day`` (Monday)."""
    monday = day - timedelta(days=day.isoweekday() - 1)
    zone = resolve_timezone(tz)
    start_local = datetime.combine(monday, time.min, tzinfo=zone)
    end_local = datetime.combine(monday + timedelta(days=7), time.min, tzinfo=zone)
    return (
        start_local.astimezone(timezone.utc),
        end_local.astimezone(timezone.utc),
    )


def _first_of_next_month(day: date) -> date:
    if day.month == 12:
        return date(day.year + 1, 1, 1)
    return date(day.year, day.month + 1, 1)


def _first_of_previous_month(day: date) -> date:
    if day.month == 1:
        return date(day.year - 1, 12, 1)
    return date(day.year, day.month - 1, 1)


def local_month_bounds(day: date, tz: tzinfo | None = None) -> tuple[datetime, datetime]:
    """Return the UTC half-open interval for the local calendar month containing ``day``."""
    zone = resolve_timezone(tz)
    first = day.replace(day=1)
    start_local = datetime.combine(first, time.min, tzinfo=zone)
    end_local = datetime.combine(_first_of_next_month(first), time.min, tzinfo=zone)
    return (
        start_local.astimezone(timezone.utc),
        end_local.astimezone(timezone.utc),
    )


def period_bounds(
    kind: str, day: date, tz: tzinfo | None = None
) -> tuple[datetime, datetime]:
    """Return UTC boundaries for a ``day``, ``week``, or ``month`` period."""
    if kind == "day":
        return local_day_bounds(day, tz)
    if kind == "week":
        return local_week_bounds(day, tz)
    if kind == "month":
        return local_month_bounds(day, tz)
    raise ValueError(f"kind must be 'day', 'week', or 'month', got {kind!r}")


__all__ = [
    "DECIMAL_GB_BYTES",
    "BITS_PER_BYTE",
    "DECIMAL_MBPS_BITS",
    "VOLUME_UNITS",
    "SPEED_UNITS",
    "DEFAULT_VOLUME_UNIT",
    "DEFAULT_SPEED_UNIT",
    "normalize_volume_unit",
    "normalize_speed_unit",
    "bytes_in_unit",
    "unit_to_bytes",
    "format_volume",
    "format_speed",
    "bytes_to_gb",
    "gb_to_bytes",
    "bytes_per_second_to_mbps",
    "byte_delta_to_mbps",
    "format_gb",
    "format_mbps",
    "format_duration",
    "parse_utc",
    "format_utc",
    "to_local",
    "format_local_timestamp",
    "format_local_iso",
    "local_timezone",
    "resolve_timezone",
    "local_day_bounds",
    "local_week_bounds",
    "local_month_bounds",
    "period_bounds",
]
