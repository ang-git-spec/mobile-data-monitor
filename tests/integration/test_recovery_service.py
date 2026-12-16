"""US6 integration tests: Resume, Finalize, gap exclusion, and no double counting."""

from __future__ import annotations

import pytest

from fakes import FakeClock, FakeTrafficSource, make_connection

from mobile_data_monitor.domain.periods import period_for
from mobile_data_monitor.services.recovery_service import RecoveryService
from mobile_data_monitor.services.repository import initialize_database
from mobile_data_monitor.services.session_service import SessionService


def _service(repository, clock: FakeClock) -> SessionService:
    return SessionService(
        repository,
        FakeTrafficSource(
            clock=clock,
            initial_rx=0,
            initial_tx=0,
            rx_step=250_000,
            tx_step=125_000,
        ),
        clock,
    )


def _advance(service: SessionService, clock: FakeClock, seconds: int) -> None:
    for _ in range(seconds):
        clock.advance(1)
        service.tick()


def _crash_scenario(tmp_database_path, crash_after: int = 75, downtime: int = 300):
    """Run a session, abandon its service (crash), advance the clock, reopen."""
    clock = FakeClock()
    repository = initialize_database(tmp_database_path)
    connection = repository.insert_connection(make_connection(id=None))
    crashed = _service(repository, clock)
    crashed.start(connection)
    _advance(crashed, clock, crash_after)
    crash_snapshot = crashed.get_snapshot()

    # Abrupt termination: no stop(), no checkpoint deletion. A new process opens
    # the same database with a fresh clock instance advanced by the downtime.
    clock.advance(downtime)
    restarted = _service(repository, clock)
    recovery = RecoveryService(repository, clock, restarted)
    return repository, connection, clock, crashed, crash_snapshot, restarted, recovery


def test_detect_resume_preserves_totals_excludes_gap_and_keeps_counting(
    tmp_database_path,
) -> None:
    (
        repository,
        _connection,
        clock,
        _crashed,
        crash_snapshot,
        restarted,
        recovery,
    ) = _crash_scenario(tmp_database_path)

    candidate = recovery.detect()
    assert candidate is not None
    assert candidate.session.state == "interrupted"
    assert candidate.checkpoint is not None
    assert candidate.gap_seconds() >= 300
    # The checkpoint is at most one 30-second interval behind the crash.
    assert candidate.duration_seconds <= crash_snapshot.duration_seconds
    assert crash_snapshot.duration_seconds - candidate.duration_seconds <= 30
    assert candidate.total_bytes <= crash_snapshot.total_bytes
    assert (
        crash_snapshot.total_bytes - candidate.total_bytes <= 375_000 * 30
    )

    preserved_rx = candidate.rx_bytes
    preserved_tx = candidate.tx_bytes
    preserved_duration = candidate.duration_seconds
    gap = candidate.gap_seconds()

    snapshot = recovery.resume()
    assert snapshot.state == "monitoring"
    assert restarted.is_active is True
    session = repository.get_session(candidate.session_id)
    assert session.state == "active"
    assert session.recovery_gap_seconds >= gap
    assert snapshot.rx_bytes == preserved_rx
    assert snapshot.tx_bytes == preserved_tx
    # The downtime is excluded: duration continues from the checkpoint value.
    assert snapshot.duration_seconds == preserved_duration

    gaps = repository.list_gaps(candidate.session_id)
    recovery_gaps = [item for item in gaps if item.kind == "recovery"]
    assert len(recovery_gaps) == 1
    assert recovery_gaps[0].duration_seconds == gap
    assert recovery_gaps[0].started_at_utc == candidate.anchor_at_utc

    # Continuing for 10 seconds adds exactly 10 seconds and new counter deltas.
    _advance(restarted, clock, 10)
    continued = restarted.get_snapshot()
    assert continued.duration_seconds == preserved_duration + 10
    assert continued.rx_bytes == preserved_rx + 10 * 250_000
    assert continued.tx_bytes == preserved_tx + 10 * 125_000

    # Detection is resolved for this process and never prompts again.
    assert recovery.detect() is None
    repository.close()


def test_finalize_ends_at_checkpoint_and_marks_recovered(tmp_database_path) -> None:
    repository, _connection, _clock, _crashed, _snapshot, _restarted, recovery = (
        _crash_scenario(tmp_database_path)
    )
    candidate = recovery.detect()
    assert candidate is not None
    checkpoint = candidate.checkpoint
    assert checkpoint is not None
    gap = candidate.gap_seconds()

    session = recovery.finalize()
    assert session.state == "recovered"
    assert session.ended_at_utc == checkpoint.checked_at_utc
    assert session.duration_seconds == checkpoint.duration_seconds
    assert session.rx_bytes == checkpoint.rx_bytes
    assert session.tx_bytes == checkpoint.tx_bytes
    assert session.recovery_gap_seconds >= gap
    assert repository.get_checkpoint(session.id) is None

    stored = repository.get_session(session.id)
    assert stored.state == "recovered"
    assert stored.ended_at_utc == checkpoint.checked_at_utc
    detail = repository.get_session_detail(session.id)
    assert detail is not None
    assert detail.had_interruption is True
    assert any(gap.kind == "recovery" for gap in detail.gaps)

    # No prompt remains after finalization.
    assert recovery.detect() is None
    repository.close()


def test_no_prompt_after_a_clean_stop(tmp_database_path) -> None:
    clock = FakeClock()
    repository = initialize_database(tmp_database_path)
    connection = repository.insert_connection(make_connection(id=None))
    service = _service(repository, clock)
    service.start(connection)
    _advance(service, clock, 35)
    service.stop()

    recovery = RecoveryService(repository, clock, service)
    assert recovery.detect() is None
    assert repository.get_open_session() is None
    repository.close()


def test_resume_then_stop_does_not_double_count_samples(tmp_database_path) -> None:
    (
        repository,
        _connection,
        clock,
        _crashed,
        _snapshot,
        restarted,
        recovery,
    ) = _crash_scenario(tmp_database_path, crash_after=65, downtime=120)
    candidate = recovery.detect()
    assert candidate is not None
    recovery.resume()
    _advance(restarted, clock, 65)
    restarted.stop()

    session = repository.get_session(candidate.session_id)
    assert session.state == "completed"
    sample_rx = sum(
        sample.rx_delta_bytes
        for sample in repository.list_usage_samples(candidate.session_id)
    )
    # Session usage equals exactly the sum of recorded sample deltas; the downtime
    # contributed no samples and therefore no usage.
    assert session.rx_bytes == sample_rx
    samples = repository.list_usage_samples(candidate.session_id)
    assert all(
        sample.sampled_at_utc >= candidate.anchor_at_utc for sample in samples
    )
    stats = repository.period_statistics(period_for(session.started_at_utc, "day"))
    assert stats.rx_bytes == sample_rx
    repository.close()


def test_finalize_requires_detection_and_reports_unfinished_session(
    tmp_database_path,
) -> None:
    clock = FakeClock()
    repository = initialize_database(tmp_database_path)
    recovery = RecoveryService(repository, clock)
    assert recovery.detect() is None
    with pytest.raises(Exception):
        recovery.finalize()
    repository.close()
