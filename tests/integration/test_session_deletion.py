"""US2 deletion confirmation, cascade, and statistics invalidation (T045)."""

from __future__ import annotations

import pytest

from mobile_data_monitor.domain.models import SessionGap, SpeedDropEvent, UsageSample
from mobile_data_monitor.services.session_service import (
    DeletionNotConfirmed,
    SessionAlreadyActive,
    SessionService,
)
from fakes import FIXED_TS, FIXED_TS_LATER, FakeClock, FakeTrafficSource, make_connection, make_session


def _service(repository, clock: FakeClock) -> SessionService:
    return SessionService(
        repository,
        FakeTrafficSource(clock=clock, initial_rx=0, initial_tx=0, rx_step=10, tx_step=5),
        clock,
    )


def test_delete_requires_confirmation_and_cascades(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    keep = repository.insert_session(
        make_session(
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T14:00:00Z",
            ended_at_utc="2026-12-14T14:10:00Z",
            duration_seconds=600,
            rx_bytes=1_000,
            tx_bytes=500,
        )
    )
    doomed = repository.insert_session(
        make_session(
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T15:00:00Z",
            ended_at_utc="2026-12-14T15:10:00Z",
            duration_seconds=600,
            rx_bytes=2_000,
            tx_bytes=1_000,
        )
    )
    repository.insert_usage_sample(
        UsageSample(
            session_id=doomed.id,
            sampled_at_utc=FIXED_TS_LATER,
            interval_seconds=60,
            rx_bytes_cumulative=2_000,
            tx_bytes_cumulative=1_000,
            rx_delta_bytes=2_000,
            tx_delta_bytes=1_000,
            down_mbps=1.0,
            up_mbps=0.5,
        )
    )
    repository.insert_gap(
        SessionGap(
            session_id=doomed.id,
            kind="connection",
            started_at_utc=FIXED_TS,
            ended_at_utc=FIXED_TS_LATER,
            duration_seconds=600,
        )
    )
    repository.insert_speed_drop(
        SpeedDropEvent(
            session_id=doomed.id,
            connection_id=connection.id,
            direction="down",
            started_at_utc=FIXED_TS,
            observed_mbps=1.0,
            baseline_mbps=10.0,
            cycle_usage_bytes=100,
            created_at_utc=FIXED_TS,
        )
    )

    service = _service(repository, FakeClock())
    assert repository.total_usage_bytes() == 4_500
    assert repository.total_session_seconds() == 1_200

    with pytest.raises(DeletionNotConfirmed):
        service.delete_session(doomed.id, confirmed=False)
    assert repository.get_session(doomed.id) is not None
    assert repository.count_sessions() == 2

    assert service.delete_session(doomed.id, confirmed=True) is True

    assert repository.get_session(doomed.id) is None
    assert repository.get_session(keep.id) is not None
    assert repository.count_sessions() == 1
    assert repository.list_usage_samples(doomed.id) == []
    assert repository.list_gaps(doomed.id) == []
    assert repository.list_speed_drops(session_id=doomed.id) == []

    # Statistics are invalidated immediately, not after a restart.
    assert repository.total_usage_bytes() == 1_500
    assert repository.total_session_seconds() == 600
    assert repository.list_session_summaries(limit=10)[0].id == keep.id


def test_deleting_the_active_session_is_refused(repository) -> None:
    clock = FakeClock()
    service = _service(repository, clock)
    connection = repository.insert_connection(make_connection(id=None))
    started = service.start(connection)

    with pytest.raises(SessionAlreadyActive):
        service.delete_session(started.session_id, confirmed=True)

    assert repository.get_session(started.session_id) is not None
    service.stop()
