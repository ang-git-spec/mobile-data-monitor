"""US9 integration test: deleting a drop event falls back to insufficient data."""

from __future__ import annotations

from fakes import make_connection, make_session

from mobile_data_monitor.domain.correlation import correlate_drop_usage
from mobile_data_monitor.domain.models import SpeedDropEvent


def test_deleting_a_drop_event_removes_the_estimate(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T10:00:00Z",
            ended_at_utc="2026-12-14T14:00:00Z",
            created_at_utc="2026-12-14T10:00:00Z",
            updated_at_utc="2026-12-14T14:00:00Z",
        )
    )
    events = [
        repository.insert_speed_drop(
            SpeedDropEvent(
                session_id=session.id,
                connection_id=connection.id,
                direction="down",
                started_at_utc=f"2026-12-14T1{index}:00:00Z",
                observed_mbps=2.0,
                baseline_mbps=10.0,
                cycle_usage_bytes=(5 + index) * 1_000_000_000,
                created_at_utc=f"2026-12-14T1{index}:00:00Z",
            )
        )
        for index in range(3)
    ]

    estimate = correlate_drop_usage(
        [event.cycle_usage_bytes for event in repository.list_speed_drops()]
    )
    assert estimate.has_estimate is True
    assert estimate.median_usage_bytes == 6_000_000_000

    assert repository.delete_speed_drop(events[1].id) is True
    remaining = repository.list_speed_drops()
    assert len(remaining) == 2
    estimate = correlate_drop_usage([event.cycle_usage_bytes for event in remaining])
    assert estimate.has_estimate is False
    assert "Insufficient data" in estimate.label
    assert estimate.minimum_usage_bytes is None

    for event in remaining:
        assert repository.delete_speed_drop(event.id) is True
    assert repository.list_speed_drops() == []
    assert correlate_drop_usage([]).has_estimate is False
    assert repository.delete_speed_drop(events[0].id) is False
