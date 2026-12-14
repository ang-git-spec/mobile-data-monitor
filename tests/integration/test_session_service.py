"""US1 session start/stop, totals, duration, sample, and checkpoint tests (T033)."""

from __future__ import annotations

import sqlite3

import pytest

from mobile_data_monitor.services.session_service import (
    MeasurementUnavailable,
    NoActiveSession,
    SessionAlreadyActive,
    SessionService,
)
from mobile_data_monitor.services.traffic_source import InterfaceMissingError
from fakes import FakeClock, FakeNotifier, FakeTrafficSource, make_connection


def _build(repository, clock: FakeClock, source=None, notifier=None) -> SessionService:
    traffic = source or FakeTrafficSource(
        clock=clock,
        initial_rx=1_000,
        initial_tx=2_000,
        rx_step=250_000,
        tx_step=125_000,
    )
    return SessionService(repository, traffic, clock, notifier)


def _advance(service: SessionService, clock: FakeClock, seconds: int):
    snapshot = None
    for _ in range(seconds):
        clock.advance(1)
        snapshot = service.tick()
    return snapshot


def test_start_creates_open_session_and_initial_checkpoint(repository) -> None:
    clock = FakeClock()
    source = FakeTrafficSource(clock=clock, initial_rx=1_000, initial_tx=2_000)
    service = _build(repository, clock, source)
    connection = repository.insert_connection(make_connection(id=None))

    snapshot = service.start(connection)

    assert snapshot.state == "monitoring"
    assert snapshot.session_id is not None
    assert snapshot.rx_bytes == 0
    assert snapshot.tx_bytes == 0
    assert snapshot.duration_seconds == 0
    assert source.read_count == 1

    stored = repository.get_session(snapshot.session_id)
    assert stored.state == "active"
    assert stored.ended_at_utc is None
    checkpoint = repository.get_checkpoint(snapshot.session_id)
    assert checkpoint is not None
    assert checkpoint.duration_seconds == 0
    assert checkpoint.rx_bytes == 0


def test_ticks_track_totals_speeds_and_duration(repository) -> None:
    clock = FakeClock()
    service = _build(repository, clock)
    connection = repository.insert_connection(make_connection(id=None))
    service.start(connection)

    snapshot = _advance(service, clock, 10)

    assert snapshot.rx_bytes == 2_500_000
    assert snapshot.tx_bytes == 1_250_000
    assert snapshot.total_bytes == 3_750_000
    assert snapshot.duration_seconds == 10
    assert snapshot.down_mbps == pytest.approx(2.0)
    assert snapshot.up_mbps == pytest.approx(1.0)
    assert snapshot.eval_down_mbps == pytest.approx(2.0)
    assert snapshot.connection_available is True


def test_stop_freezes_values_and_persists_completed_session(repository) -> None:
    clock = FakeClock()
    source = FakeTrafficSource(
        clock=clock, initial_rx=0, initial_tx=0, rx_step=250_000, tx_step=125_000
    )
    service = _build(repository, clock, source)
    connection = repository.insert_connection(make_connection(id=None))
    started = service.start(connection)
    _advance(service, clock, 10)

    snapshot = service.stop()

    assert snapshot.state == "stopped"
    assert snapshot.rx_bytes == 2_500_000
    assert snapshot.tx_bytes == 1_250_000
    assert snapshot.duration_seconds == 10
    assert service.is_active is False

    stored = repository.get_session(started.session_id)
    assert stored.state == "completed"
    assert stored.ended_at_utc is not None
    assert stored.duration_seconds == 10
    assert stored.rx_bytes == 2_500_000
    assert stored.tx_bytes == 1_250_000
    assert repository.get_checkpoint(started.session_id) is None

    samples = repository.list_usage_samples(started.session_id)
    assert len(samples) == 1
    assert samples[0].interval_seconds == 10
    assert samples[0].rx_delta_bytes == 2_500_000
    assert samples[0].tx_delta_bytes == 1_250_000

    reads_after_stop = source.read_count
    frozen = service.tick()
    assert frozen == snapshot
    assert source.read_count == reads_after_stop


def test_thirty_second_checkpoint_is_written(repository) -> None:
    clock = FakeClock()
    service = _build(repository, clock)
    connection = repository.insert_connection(make_connection(id=None))
    started = service.start(connection)

    _advance(service, clock, 29)
    checkpoint = repository.get_checkpoint(started.session_id)
    assert checkpoint.duration_seconds == 0
    assert checkpoint.rx_bytes == 0
    assert repository.count_usage_samples(started.session_id) == 0

    snapshot = _advance(service, clock, 1)
    checkpoint = repository.get_checkpoint(started.session_id)
    assert checkpoint.duration_seconds == 30
    assert checkpoint.rx_bytes == 7_500_000
    assert checkpoint.tx_bytes == 3_750_000
    assert snapshot.duration_seconds == 30

    stored = repository.get_session(started.session_id)
    assert stored.duration_seconds == 30
    assert stored.rx_bytes == 7_500_000


def test_sixty_second_usage_sample_is_written(repository) -> None:
    clock = FakeClock()
    service = _build(repository, clock)
    connection = repository.insert_connection(make_connection(id=None))
    started = service.start(connection)

    snapshot = _advance(service, clock, 60)

    samples = repository.list_usage_samples(started.session_id)
    assert len(samples) == 1
    sample = samples[0]
    assert sample.interval_seconds == 60
    assert sample.rx_bytes_cumulative == 15_000_000
    assert sample.tx_bytes_cumulative == 7_500_000
    assert sample.rx_delta_bytes == 15_000_000
    assert sample.down_mbps == pytest.approx(2.0)
    assert sample.up_mbps == pytest.approx(1.0)
    assert snapshot.last_sample_at_utc == sample.sampled_at_utc

    checkpoint = repository.get_checkpoint(started.session_id)
    assert checkpoint.last_sample_at_utc == sample.sampled_at_utc


def test_counter_reset_records_gap_and_keeps_totals(repository) -> None:
    clock = FakeClock()
    source = FakeTrafficSource(
        clock=clock,
        initial_rx=5_000_000,
        initial_tx=3_000_000,
        rx_step=500_000,
        tx_step=500_000,
    )
    service = _build(repository, clock, source)
    connection = repository.insert_connection(make_connection(id=None))
    started = service.start(connection)

    clock.advance(1)
    assert service.tick().rx_bytes == 500_000

    source.queue((1_000, 2_000))
    clock.advance(1)
    snapshot = service.tick()
    assert snapshot.counter_reset_count == 1
    assert snapshot.rx_bytes == 500_000
    assert snapshot.tx_bytes == 500_000

    gaps = repository.list_gaps(started.session_id)
    assert len(gaps) == 1
    assert gaps[0].kind == "counter_reset"
    assert gaps[0].duration_seconds == 0

    clock.advance(1)
    snapshot = service.tick()
    assert snapshot.rx_bytes == 1_000_000


def test_long_interval_records_suspend_gap_without_fabricated_bytes(repository) -> None:
    clock = FakeClock()
    service = _build(repository, clock)
    connection = repository.insert_connection(make_connection(id=None))
    started = service.start(connection)

    clock.advance(6)
    snapshot = service.tick()

    assert snapshot.rx_bytes == 0
    assert snapshot.duration_seconds == 6
    gaps = repository.list_gaps(started.session_id)
    assert len(gaps) == 1
    assert gaps[0].kind == "suspend"
    assert gaps[0].duration_seconds == 6


def test_connection_failure_pauses_and_same_source_recovery_resumes(repository) -> None:
    clock = FakeClock()
    source = FakeTrafficSource(clock=clock, initial_rx=1_000, initial_tx=2_000)
    notifier = FakeNotifier()
    service = _build(repository, clock, source, notifier)
    connection = repository.insert_connection(make_connection(id=None))
    started = service.start(connection)

    source.queue(InterfaceMissingError("gone"))
    clock.advance(1)
    paused = service.tick()
    assert paused.state == "paused"
    assert paused.connection_available is False
    assert paused.last_error == "interface_missing"
    assert paused.rx_bytes == 0
    assert notifier.notifications[-1]["kind"] == "connection_lost"

    source.queue((300_000, 200_000))
    clock.advance(1)
    resumed = service.tick()
    assert resumed.state == "monitoring"
    assert resumed.connection_available is True
    assert resumed.rx_bytes == 299_000
    assert notifier.notifications[-1]["kind"] == "connection_restored"

    gaps = repository.list_gaps(started.session_id)
    assert [gap.kind for gap in gaps] == ["connection"]
    assert gaps[0].duration_seconds == 1


def test_start_fails_when_counters_are_unavailable(repository) -> None:
    clock = FakeClock()
    source = FakeTrafficSource(clock=clock, script=[InterfaceMissingError("gone")])
    service = _build(repository, clock, source)
    connection = repository.insert_connection(make_connection(id=None))

    with pytest.raises(MeasurementUnavailable):
        service.start(connection)
    assert repository.get_open_session() is None


def test_start_rejects_double_start_and_stop_requires_an_active_session(repository) -> None:
    clock = FakeClock()
    service = _build(repository, clock)
    connection = repository.insert_connection(make_connection(id=None))

    with pytest.raises(NoActiveSession):
        service.stop()

    service.start(connection)
    with pytest.raises(SessionAlreadyActive):
        service.start(connection)


def test_disk_write_failure_is_surfaced_without_stopping_measurement(
    repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FakeClock()
    notifier = FakeNotifier()
    service = _build(repository, clock, notifier=notifier)
    connection = repository.insert_connection(make_connection(id=None))
    service.start(connection)

    def fail(_sample):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(repository, "insert_usage_sample", fail)
    snapshot = _advance(service, clock, 60)

    assert snapshot.state == "monitoring"
    assert snapshot.last_error == "disk_write_failed"
    assert snapshot.rx_bytes > 0
    assert repository.count_usage_samples(snapshot.session_id) == 0
    assert notifier.notifications[-1]["kind"] == "disk_write_failed"
