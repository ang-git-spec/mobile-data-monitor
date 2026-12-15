"""US2 history persistence, ordering, detail, and pagination tests (T044)."""

from __future__ import annotations

import pytest

from mobile_data_monitor.domain.models import SessionGap, SpeedDropEvent
from mobile_data_monitor.services.repository import initialize_database
from mobile_data_monitor.services.session_service import SessionService
from fakes import FakeClock, FakeTrafficSource, make_connection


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


def test_completed_sessions_are_saved_ordered_and_survive_reopen(
    tmp_database_path,
) -> None:
    clock = FakeClock()
    repository = initialize_database(tmp_database_path)
    service = _service(repository, clock)
    connection = repository.insert_connection(make_connection(id=None))

    first = service.start(connection)
    _advance(service, clock, 10)
    service.stop()
    clock.advance(20)

    second = service.start(connection)
    _advance(service, clock, 30)
    service.stop()
    clock.advance(20)

    third = service.start(connection)
    _advance(service, clock, 60)
    service.stop()

    assert repository.count_sessions() == 3
    assert service.is_active is False
    ids = [first.session_id, second.session_id, third.session_id]
    for session_id in ids:
        stored = repository.get_session(session_id)
        assert stored.state == "completed"
        assert repository.get_checkpoint(session_id) is None

    # Add representative child rows so detail rendering has real content.
    repository.insert_gap(
        SessionGap(
            session_id=second.session_id,
            kind="connection",
            started_at_utc="2026-12-14T16:00:35Z",
            ended_at_utc="2026-12-14T16:00:40Z",
            duration_seconds=5,
            note="connection unavailable",
        )
    )
    repository.insert_speed_drop(
        SpeedDropEvent(
            session_id=second.session_id,
            connection_id=connection.id,
            direction="down",
            started_at_utc="2026-12-14T16:00:40Z",
            observed_mbps=8.0,
            baseline_mbps=40.0,
            cycle_usage_bytes=1_000_000,
            created_at_utc="2026-12-14T16:00:40Z",
        )
    )

    expected = {
        summary.id: (
            summary.started_at_utc,
            summary.duration_seconds,
            summary.rx_bytes,
            summary.tx_bytes,
        )
        for summary in repository.list_session_summaries(limit=10)
    }
    repository.close()

    reopened = initialize_database(tmp_database_path)
    try:
        summaries = reopened.list_session_summaries(limit=10)
        assert [summary.id for summary in summaries] == [
            third.session_id,
            second.session_id,
            first.session_id,
        ]
        for summary in summaries:
            assert (
                summary.started_at_utc,
                summary.duration_seconds,
                summary.rx_bytes,
                summary.tx_bytes,
            ) == expected[summary.id]
            assert summary.connection_name == "Phone hotspot"
            assert summary.state == "completed"

        # Bounded page queries never require materializing the full history.
        page = reopened.list_session_summaries(limit=2, offset=1)
        assert [summary.id for summary in page] == [
            second.session_id,
            first.session_id,
        ]

        detail = reopened.get_session_detail(second.session_id)
        assert detail is not None
        assert detail.session.duration_seconds == 30
        assert detail.total_bytes == 11_250_000
        assert detail.connection.display_name == "Phone hotspot"
        assert detail.had_interruption is True
        assert [gap.kind for gap in detail.gaps] == ["connection"]
        assert len(detail.drop_events) == 1
        assert detail.drop_events[0].direction == "down"

        continuous = reopened.get_session_detail(first.session_id)
        assert continuous is not None
        assert continuous.had_interruption is False
        assert continuous.interruption_status == "Continuous"
    finally:
        reopened.close()


def test_history_summary_marks_interrupted_and_recovered_states(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    from fakes import make_session

    recovered = repository.insert_session(
        make_session(
            connection_id=connection.id,
            state="recovered",
            started_at_utc="2026-12-14T15:00:00Z",
            ended_at_utc="2026-12-14T15:10:00Z",
            duration_seconds=480,
        )
    )
    repository.insert_gap(
        SessionGap(
            session_id=recovered.id,
            kind="recovery",
            started_at_utc="2026-12-14T15:05:00Z",
            ended_at_utc="2026-12-14T15:07:00Z",
            duration_seconds=120,
        )
    )

    summary = repository.list_session_summaries(limit=1)[0]
    assert summary.had_interruption is True
    assert "Recovered" in summary.interruption_status


def test_detail_returns_none_for_missing_session(repository) -> None:
    assert repository.get_session_detail(9999) is None
