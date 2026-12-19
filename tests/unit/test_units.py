"""Unit tests for decimal units, duration, and local-time formatting (T025)."""

from __future__ import annotations

from datetime import timezone

import pytest

from mobile_data_monitor.domain.units import (
    byte_delta_to_mbps,
    bytes_per_second_to_mbps,
    bytes_to_gb,
    format_duration,
    format_gb,
    format_local_timestamp,
    format_mbps,
    gb_to_bytes,
    parse_utc,
    to_local,
)


def test_bytes_to_decimal_gb() -> None:
    assert bytes_to_gb(0) == 0.0
    assert bytes_to_gb(1_000_000_000) == 1.0
    assert bytes_to_gb(1_500_000_000) == 1.5
    assert bytes_to_gb(123_456_789) == pytest.approx(0.123456789)


def test_gb_to_bytes_round_trip() -> None:
    assert gb_to_bytes(1.5) == 1_500_000_000
    assert gb_to_bytes(0) == 0


def test_format_gb_uses_decimal_units() -> None:
    assert format_gb(1_234_000_000) == "1.234 GB"
    assert format_gb(0) == "0.000 GB"
    assert format_gb(1_234_000_000, decimals=2) == "1.23 GB"


def test_bytes_per_second_to_mbps() -> None:
    assert bytes_per_second_to_mbps(0) == 0.0
    assert bytes_per_second_to_mbps(1_000_000) == 8.0
    assert bytes_per_second_to_mbps(125_000) == 1.0


def test_byte_delta_to_mbps_uses_actual_elapsed_time() -> None:
    assert byte_delta_to_mbps(1_000_000, 1.0) == 8.0
    assert byte_delta_to_mbps(1_000_000, 2.0) == 4.0
    assert byte_delta_to_mbps(0, 1.0) == 0.0
    assert byte_delta_to_mbps(1_000_000, 0) == 0.0


def test_format_mbps() -> None:
    assert format_mbps(8) == "8.00 Mbps"
    assert format_mbps(0.126) == "0.13 Mbps"
    assert format_mbps(12.345, decimals=1) == "12.3 Mbps"


def test_format_duration() -> None:
    assert format_duration(0) == "00:00:00"
    assert format_duration(59) == "00:00:59"
    assert format_duration(60) == "00:01:00"
    assert format_duration(3661) == "01:01:01"
    assert format_duration(90_000) == "25:00:00"


def test_duration_rejects_negative_values() -> None:
    with pytest.raises(ValueError):
        format_duration(-1)


def test_parse_utc_accepts_z_suffix_and_offsets() -> None:
    parsed = parse_utc("2026-12-14T16:00:00Z")
    assert parsed.tzinfo is not None
    assert parsed.utcoffset().total_seconds() == 0
    offset = parse_utc("2026-12-14T12:00:00-04:00")
    assert offset == parsed


def test_local_timestamp_conversion() -> None:
    local = to_local("2026-12-14T16:00:00Z", timezone.utc)
    assert local.hour == 16
    assert format_local_timestamp("2026-12-14T16:00:00Z", timezone.utc) == (
        "2026-12-14 16:00:00 UTC"
    )


def test_volume_units_scale_from_the_same_byte_count() -> None:
    from mobile_data_monitor.domain.units import (
        format_volume,
        normalize_volume_unit,
    )

    assert format_volume(1_500_000_000) == "1.500 GB"
    assert format_volume(1_500_000_000, "GB") == "1.500 GB"
    assert format_volume(1_500_000_000, "MB") == "1500.000 MB"
    assert format_volume(1_500_000_000, "KB") == "1500000.000 KB"
    assert format_volume(0, "MB") == "0.000 MB"
    assert normalize_volume_unit(None) == "GB"
    assert normalize_volume_unit("mb") == "MB"
    with pytest.raises(ValueError):
        normalize_volume_unit("TB")
    with pytest.raises(ValueError):
        format_volume(-1)


def test_speed_units_scale_from_decimal_mbps() -> None:
    from mobile_data_monitor.domain.units import format_speed, normalize_speed_unit

    assert format_speed(12.5) == "12.50 Mbps"
    assert format_speed(12.5, "Mbps") == "12.50 Mbps"
    assert format_speed(12.5, "Kbps") == "12500.00 Kbps"
    assert format_speed(0, "Kbps") == "0.00 Kbps"
    assert normalize_speed_unit(None) == "Mbps"
    assert normalize_speed_unit("kbps") == "Kbps"
    with pytest.raises(ValueError):
        normalize_speed_unit("Gbps")
    with pytest.raises(ValueError):
        format_speed(-1)


def test_bytes_in_unit_returns_numeric_values_for_each_unit() -> None:
    from mobile_data_monitor.domain.units import bytes_in_unit

    assert bytes_in_unit(1_500_000_000) == 1.5
    assert bytes_in_unit(1_500_000_000, "GB") == 1.5
    assert bytes_in_unit(1_500_000_000, "MB") == 1500.0
    assert bytes_in_unit(1_500_000_000, "KB") == 1_500_000.0
    with pytest.raises(ValueError):
        bytes_in_unit(-1)
    with pytest.raises(ValueError):
        bytes_in_unit(1, "TB")


def test_unit_to_bytes_inverts_bytes_in_unit() -> None:
    from mobile_data_monitor.domain.units import bytes_in_unit, unit_to_bytes

    for unit in ("GB", "MB", "KB"):
        for value in (0.5, 1, 2.5, 123.456):
            assert bytes_in_unit(unit_to_bytes(value, unit), unit) == pytest.approx(
                value
            )
    assert unit_to_bytes(2.5, "GB") == 2_500_000_000
    assert unit_to_bytes(500, "MB") == 500_000_000
    assert unit_to_bytes(250, "KB") == 250_000
    with pytest.raises(ValueError):
        unit_to_bytes(-1)
    with pytest.raises(ValueError):
        unit_to_bytes(1, "TB")
