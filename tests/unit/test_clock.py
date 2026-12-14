"""Clock contract tests (T028): progression, wall isolation, and suspend jumps."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from mobile_data_monitor.services.clock import SystemClock
from fakes import FakeClock


def test_system_clock_progresses() -> None:
    clock = SystemClock()
    monotonic_a = clock.monotonic()
    boottime_a = clock.boottime()
    monotonic_b = clock.monotonic()
    boottime_b = clock.boottime()
    assert monotonic_b >= monotonic_a
    assert boottime_b >= boottime_a


def test_system_clock_wall_time_is_utc_and_formats_with_z() -> None:
    clock = SystemClock()
    assert clock.wall_time().tzinfo is timezone.utc
    assert clock.now_utc_iso().endswith("Z")


def test_fake_clock_advance_moves_all_sources() -> None:
    clock = FakeClock(monotonic=100.0)
    start_wall = clock.wall_time()
    clock.advance(5)
    assert clock.monotonic() == 105.0
    assert clock.boottime() == 105.0
    assert clock.wall_time() == start_wall + timedelta(seconds=5)


def test_wall_clock_change_does_not_affect_duration_sources() -> None:
    clock = FakeClock(monotonic=100.0, boottime=200.0)
    before_monotonic = clock.monotonic()
    before_boottime = clock.boottime()
    clock.set_wall(datetime(2030, 1, 1, tzinfo=timezone.utc))
    assert clock.monotonic() == before_monotonic
    assert clock.boottime() == before_boottime
    assert clock.wall_time().year == 2030


def test_suspend_jump_advances_boottime_but_not_monotonic() -> None:
    clock = FakeClock(monotonic=100.0, boottime=100.0)
    clock.advance_suspend(300)
    assert clock.boottime() == 400.0
    assert clock.monotonic() == 100.0
