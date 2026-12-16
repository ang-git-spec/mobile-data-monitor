"""US9 integration tests: cycle configuration, boundary search, and event listing."""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from fakes import make_connection, make_session

from mobile_data_monitor.domain.correlation import correlate_drop_usage
from mobile_data_monitor.domain.models import SpeedDropEvent, UsageSample

TZ = ZoneInfo("America/New_York")


def _connection(repository):
    return repository.insert_connection(make_connection(id=None))


def _session(repository, connection_id: int, started: str, ended: str):
    return repository.insert_session(
        make_session(
            id=None,
            connection_id=connection_id,
            state="completed",
            started_at_utc=started,
            ended_at_utc=ended,
            created_at_utc=started,
            updated_at_utc=ended,
        )
    )


def _sample(repository, session_id: int, sampled_at: str, rx: int, tx: int = 0) -> None:
    repository.insert_usage_sample(
        UsageSample(
            session_id=session_id,
            sampled_at_utc=sampled_at,
            interval_seconds=60,
            rx_bytes_cumulative=rx,
            tx_bytes_cumulative=tx,
            rx_delta_bytes=rx,
            tx_delta_bytes=tx,
            down_mbps=10.0,
            up_mbps=1.0,
        )
    )


def _drop(repository, session_id: int, connection_id: int, usage: int, when: str):
    return repository.insert_speed_drop(
        SpeedDropEvent(
            session_id=session_id,
            connection_id=connection_id,
            direction="down",
            started_at_utc=when,
            observed_mbps=2.0,
            baseline_mbps=10.0,
            cycle_usage_bytes=usage,
            created_at_utc=when,
        )
    )


def test_default_cycle_is_first_of_month_and_sums_only_in_cycle_samples(
    repository,
) -> None:
    connection = _connection(repository)
    session = _session(
        repository, connection.id, "2026-11-20T10:00:00Z", "2026-12-14T15:00:00Z"
    )
    _sample(repository, session.id, "2026-11-30T04:00:00Z", 1_000_000_000)
    _sample(repository, session.id, "2026-12-01T05:00:00Z", 2_000_000_000)
    _sample(repository, session.id, "2026-12-14T15:00:00Z", 3_000_000_000)

    now = "2026-12-14T16:00:00Z"
    cycle = repository.ensure_usage_cycle(now, TZ)
    assert cycle.start_day == 1
    assert cycle.anchor_date == "2026-12-01"
    assert repository.cycle_start_at_utc(cycle, now, TZ) == "2026-12-01T05:00:00Z"
    assert repository.cycle_usage_bytes(cycle, now, TZ) == 5_000_000_000


def test_start_day_change_reanchors_and_reset_preserves_history(repository) -> None:
    connection = _connection(repository)
    session = _session(
        repository, connection.id, "2026-12-01T00:00:00Z", "2026-12-14T15:00:00Z"
    )
    _sample(repository, session.id, "2026-12-01T05:00:00Z", 2_000_000_000)
    _sample(repository, session.id, "2026-12-14T15:00:00Z", 3_000_000_000)
    now = "2026-12-14T16:00:00Z"
    repository.ensure_usage_cycle(now, TZ)
    sessions_before = repository.count_sessions()
    samples_before = repository.count_usage_samples(session.id)

    cycle = repository.set_cycle_start_day(15, now, TZ)
    assert cycle.start_day == 15
    assert cycle.anchor_date == "2026-12-14"
    # Dec 15 is in the future, so the anchor (Dec 14) starts the new cycle.
    assert repository.cycle_start_at_utc(cycle, now, TZ) == "2026-12-14T05:00:00Z"
    assert repository.cycle_usage_bytes(cycle, now, TZ) == 3_000_000_000

    # The next boundary replaces the anchor floor.
    later = "2027-01-16T16:00:00Z"
    assert repository.cycle_start_at_utc(cycle, later, TZ) == "2027-01-15T05:00:00Z"

    reset_at = "2026-12-14T15:30:00Z"
    cycle = repository.reset_cycle_usage(reset_at, TZ)
    assert cycle.reset_at_utc == reset_at
    assert repository.cycle_usage_bytes(cycle, "2026-12-14T16:00:00Z", TZ) == 0
    _sample(repository, session.id, "2026-12-14T15:45:00Z", 500_000_000)
    assert (
        repository.cycle_usage_bytes(cycle, "2026-12-14T16:00:00Z", TZ)
        == 500_000_000
    )

    # Nothing was deleted by changing or resetting the cycle.
    assert repository.count_sessions() == sessions_before
    assert repository.count_usage_samples(session.id) == samples_before + 1


def test_month_length_clamping_in_boundary_search(repository) -> None:
    now_feb_28 = "2026-02-28T16:00:00Z"
    cycle = repository.set_cycle_start_day(31, now_feb_28, TZ)
    assert cycle.anchor_date == "2026-02-28"
    # February 2026 has 28 days, so day 31 clamps to the 28th.
    assert repository.cycle_start_at_utc(cycle, now_feb_28, TZ) == (
        "2026-02-28T05:00:00Z"
    )
    # On March 1 the most recent clamped boundary is still February 28.
    assert repository.cycle_start_at_utc(
        cycle, "2026-03-01T12:00:00Z", TZ
    ) == "2026-02-28T05:00:00Z"
    # On March 31 the March boundary takes over.
    assert repository.cycle_start_at_utc(
        cycle, "2026-03-31T12:00:00Z", TZ
    ) == "2026-03-31T04:00:00Z"


def test_boundary_across_month_end_attributes_samples_correctly(repository) -> None:
    connection = _connection(repository)
    session = _session(
        repository, connection.id, "2026-02-27T00:00:00Z", "2026-03-02T00:00:00Z"
    )
    _sample(repository, session.id, "2026-02-28T04:59:00Z", 1_000_000_000)
    _sample(repository, session.id, "2026-02-28T05:00:00Z", 2_000_000_000)
    _sample(repository, session.id, "2026-03-01T04:00:00Z", 3_000_000_000)

    now = "2026-03-01T12:00:00Z"
    cycle = repository.ensure_usage_cycle(now, TZ)
    cycle.start_day = 31
    cycle.anchor_date = "2026-01-01"
    repository.upsert_usage_cycle(cycle)

    assert repository.cycle_start_at_utc(cycle, now, TZ) == "2026-02-28T05:00:00Z"
    assert repository.cycle_usage_bytes(cycle, now, TZ) == 5_000_000_000


def test_event_listing_and_three_event_threshold(repository) -> None:
    connection = _connection(repository)
    session = _session(
        repository, connection.id, "2026-12-14T10:00:00Z", "2026-12-14T14:00:00Z"
    )
    _drop(repository, session.id, connection.id, 5_000_000_000, "2026-12-14T11:00:00Z")
    _drop(repository, session.id, connection.id, 6_000_000_000, "2026-12-14T12:00:00Z")

    events = repository.list_speed_drops()
    assert len(events) == 2
    estimate = correlate_drop_usage([event.cycle_usage_bytes for event in events])
    assert estimate.has_estimate is False
    assert "Insufficient data" in estimate.label

    _drop(repository, session.id, connection.id, 7_000_000_000, "2026-12-14T13:00:00Z")
    events = repository.list_speed_drops()
    estimate = correlate_drop_usage([event.cycle_usage_bytes for event in events])
    assert estimate.has_estimate is True
    assert estimate.minimum_usage_bytes == 5_000_000_000
    assert estimate.maximum_usage_bytes == 7_000_000_000
    assert estimate.median_usage_bytes == 6_000_000_000
