"""Unit conversion and human-readable formatting helpers.

Decimal GB (10^9 bytes) and decimal Mbps (10^6 bits per second) are used throughout the
specification, matching the units carriers and operating systems display.
"""

from __future__ import annotations

from datetime import datetime, timezone

DECIMAL_GB_BYTES = 1_000_000_000
BITS_PER_BYTE = 8
DECIMAL_MBPS_BITS = 1_000_000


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


__all__ = [
    "DECIMAL_GB_BYTES",
    "BITS_PER_BYTE",
    "DECIMAL_MBPS_BITS",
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
]
