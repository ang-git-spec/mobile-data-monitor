"""US6 unit tests: interrupted-session detection and recovery-gap math."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from fakes import FakeClock, make_connection, make_session

from mobile_data_monitor.domain.measurement import MeasurementTracker
from mobile_data_monitor.domain.models import SessionCheckpoint
from mobile_data_monitor.services.recovery_service import (
    NoInterruptedSession,
    RecoveryCandidate,
    RecoveryResumeUnavailable,
    RecoveryService,
    recovery_gap_seconds,
)


def test_recovery_gap_seconds_is_whole_seconds_and_never_negative() -> None:
    assert recovery_gap_seconds("2026-12-14T16:00:00Z", "2026-12-14T16:05:30Z") == 330
    assert recovery_gap_seconds("2026-12-14T16:00:00Z", "2026-12-14T16:00:00Z") == 0
    # A backwards clock correction must not produce a negative gap.
    assert recovery_gap_seconds("2026-12-14T16:00:00Z", "2026-12-14T15:00:00Z") == 0


def test_candidate_prefers_checkpoint_values_with_session_fallbacks() -> None:
    session = make_session(
        id=7,
        state="interrupted",
        ended_at_utc=None,
        duration_seconds=120,
        rx_bytes=2_000,
        tx_bytes=500,
    )
    connection = make_connection()
    checkpoint = SessionCheckpoint(
        session_id=7,
        checked_at_utc="2026-12-14T16:02:00Z",
        duration_seconds=120,
        rx_bytes=2_000,
        tx_bytes=500,
    )
    candidate = RecoveryCandidate(
        session=session,
        connection=connection,
        checkpoint=checkpoint,
        anchor_at_utc=checkpoint.checked_at_utc,
        detected_at_utc="2026-12-14T16:07:00Z",
    )
    assert candidate.session_id == 7
    assert candidate.duration_seconds == 120
    assert candidate.rx_bytes == 2_000
    assert candidate.tx_bytes == 500
    assert candidate.total_bytes == 2_500
    assert candidate.gap_seconds() == 300
    assert candidate.gap_seconds("2026-12-14T16:10:00Z") == 480

    fallback = RecoveryCandidate(
        session=session,
        connection=connection,
        checkpoint=None,
        anchor_at_utc="2026-12-14T16:02:00Z",
        detected_at_utc="2026-12-14T16:04:00Z",
    )
    assert fallback.duration_seconds == 120
    assert fallback.rx_bytes == 2_000
    assert fallback.tx_bytes == 500
    assert fallback.gap_seconds() == 120


def test_detect_marks_active_session_interrupted_and_is_idempotent(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="active",
            started_at_utc="2026-12-14T16:00:00Z",
            ended_at_utc=None,
            duration_seconds=90,
            rx_bytes=1_000,
            tx_bytes=200,
            created_at_utc="2026-12-14T16:00:00Z",
            updated_at_utc="2026-12-14T16:01:30Z",
        )
    )
    repository.upsert_checkpoint(
        SessionCheckpoint(
            session_id=session.id,
            checked_at_utc="2026-12-14T16:01:30Z",
            duration_seconds=90,
            rx_bytes=1_000,
            tx_bytes=200,
        )
    )
    clock = FakeClock(
        wall=datetime(2026, 12, 14, 16, 6, 30, tzinfo=timezone.utc)
    )
    service = RecoveryService(repository, clock)

    candidate = service.detect()
    assert candidate is not None
    assert repository.get_session(session.id).state == "interrupted"
    assert candidate.anchor_at_utc == "2026-12-14T16:01:30Z"
    assert candidate.gap_seconds() == 300
    assert service.pending_candidate is candidate

    # Detection again keeps the interrupted state and the same durable anchor.
    second = service.detect()
    assert second is not None
    assert second.session.state == "interrupted"
    assert second.anchor_at_utc == candidate.anchor_at_utc
    assert repository.count_sessions() == 1


def test_no_candidate_after_clean_stop_and_actions_require_one(repository) -> None:
    repository.insert_connection(make_connection(id=None))
    service = RecoveryService(repository)
    assert service.detect() is None
    with pytest.raises(NoInterruptedSession):
        service.finalize()
    with pytest.raises(NoInterruptedSession):
        service.resume()


def test_resume_requires_a_live_session_service(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="interrupted",
            ended_at_utc=None,
        )
    )
    service = RecoveryService(repository)
    candidate = service.detect()
    assert candidate is not None
    with pytest.raises(RecoveryResumeUnavailable):
        service.resume(candidate)


def test_tracker_resume_preserves_totals_and_rebaselines_counters() -> None:
    tracker = MeasurementTracker(discontinuity_seconds=5.0)
    tracker.resume(
        rx_bytes=9_000,
        tx_bytes=4_000,
        read_at_monotonic=100.0,
        rx_bytes_total=1_500,
        tx_bytes_total=600,
    )
    assert tracker.rx_bytes_total == 1_500
    assert tracker.tx_bytes_total == 600

    # Counters advanced by the downtime amount: only the new delta is attributed.
    update = tracker.update(9_500, 4_200, 101.0)
    assert update.rx_delta_bytes == 500
    assert update.tx_delta_bytes == 200
    assert update.rx_bytes_total == 2_000
    assert update.tx_bytes_total == 800
