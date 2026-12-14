"""Sysfs counter adapter failure-mode contract tests (T034)."""

from __future__ import annotations

from pathlib import Path

import pytest

from mobile_data_monitor.services.traffic_source import (
    CounterReadError,
    InterfaceMissingError,
    MalformedValueError,
    PermissionDeniedError,
    TrafficSource,
)
from fakes import FakeClock


def _make_interface(
    root: Path, name: str = "wlan0", rx: str = "1234", tx: str = "5678"
) -> Path:
    statistics = root / name / "statistics"
    statistics.mkdir(parents=True)
    (statistics / "rx_bytes").write_text(rx, encoding="ascii")
    (statistics / "tx_bytes").write_text(tx, encoding="ascii")
    return statistics


def test_reads_both_counters_and_records_monotonic_time(tmp_path: Path) -> None:
    _make_interface(tmp_path, rx="1234", tx="5678")
    clock = FakeClock(monotonic=42.0)
    source = TrafficSource(sysfs_root=tmp_path, clock=clock)

    sample = source.read_counters("wlan0")
    assert sample.interface_name == "wlan0"
    assert sample.rx_bytes == 1234
    assert sample.tx_bytes == 5678
    assert sample.read_at_monotonic == 42.0


def test_missing_file_is_typed(tmp_path: Path) -> None:
    stats = _make_interface(tmp_path)
    (stats / "rx_bytes").unlink()
    source = TrafficSource(sysfs_root=tmp_path, clock=FakeClock())
    with pytest.raises(InterfaceMissingError) as raised:
        source.read_counters("wlan0")
    assert raised.value.kind == "interface_missing"


def test_missing_interface_is_typed(tmp_path: Path) -> None:
    source = TrafficSource(sysfs_root=tmp_path, clock=FakeClock())
    with pytest.raises(InterfaceMissingError):
        source.read_counters("does-not-exist")


def test_permission_denied_is_typed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stats = _make_interface(tmp_path)
    original = Path.read_text

    def deny(self: Path, *args, **kwargs):
        if self.parent == stats:
            raise PermissionError("denied by test")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", deny)
    source = TrafficSource(sysfs_root=tmp_path, clock=FakeClock())
    with pytest.raises(PermissionDeniedError) as raised:
        source.read_counters("wlan0")
    assert raised.value.kind == "permission_denied"


@pytest.mark.parametrize("value", ["", "not-a-number", "-1", "1.5"])
def test_malformed_values_are_typed(tmp_path: Path, value: str) -> None:
    _make_interface(tmp_path, rx=value)
    source = TrafficSource(sysfs_root=tmp_path, clock=FakeClock())
    with pytest.raises(MalformedValueError) as raised:
        source.read_counters("wlan0")
    assert raised.value.kind == "malformed_value"


def test_io_error_is_typed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stats = _make_interface(tmp_path)

    def fail(self: Path, *args, **kwargs):
        if self.parent == stats:
            raise OSError("simulated I/O failure")
        return original_read(self, *args, **kwargs)

    original_read = Path.read_text
    monkeypatch.setattr(Path, "read_text", fail)
    source = TrafficSource(sysfs_root=tmp_path, clock=FakeClock())
    with pytest.raises(CounterReadError) as raised:
        source.read_counters("wlan0")
    assert raised.value.kind == "io_error"


def test_interval_greater_than_five_seconds_is_discontinuous(tmp_path: Path) -> None:
    source = TrafficSource(sysfs_root=tmp_path, clock=FakeClock())
    assert source.interval_is_discontinuous(10.0, 15.0) is False
    assert source.interval_is_discontinuous(10.0, 15.1) is True


def test_interface_name_cannot_escape_sysfs_root(tmp_path: Path) -> None:
    source = TrafficSource(sysfs_root=tmp_path, clock=FakeClock())
    with pytest.raises(InterfaceMissingError):
        source.read_counters("../etc")
