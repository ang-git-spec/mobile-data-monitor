"""US4 integration tests: statistics refresh events and period navigation."""

from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo

from fakes import FakeClock, FakeTrafficSource, make_connection, make_session

from mobile_data_monitor.domain.models import UsageSample
from mobile_data_monitor.domain.periods import Period
from mobile_data_monitor.services.session_service import SessionService

TZ = ZoneInfo("America/New_York")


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


def test_stop_and_delete_notify_statistics_listeners(tmp_database_path) -> None:
    from mobile_data_monitor.services.repository import initialize_database

    clock = FakeClock()
    repository = initialize_database(tmp_database_path)
    try:
        connection = repository.insert_connection(make_connection(id=None))
        service = _service(repository, clock)
        events: list[int] = []
        listener = lambda: events.append(1)  # noqa: E731
        service.add_change_listener(listener)
        service.add_change_listener(listener)  # duplicate registration is ignored

        day = Period("day", date(2026, 12, 14), TZ)
        assert repository.period_statistics(day).is_empty is True

        snapshot = service.start(connection)
        clock.advance(5)
        service.tick()
        service.stop()

        assert events == [1]
        stats = repository.period_statistics(day)
        assert stats.session_count == 1
        assert stats.total_bytes > 0
        assert stats.duration_seconds == 5

        deleted = service.delete_session(snapshot.session_id, confirmed=True)
        assert deleted is True
        assert events == [1, 1]
        assert repository.period_statistics(day).is_empty is True

        service.remove_change_listener(listener)
    finally:
        repository.close()


def test_recovery_mutation_notifies_and_updates_statistics(repository) -> None:
    clock = FakeClock()
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="interrupted",
            started_at_utc="2026-12-14T16:00:00Z",
            ended_at_utc=None,
            created_at_utc="2026-12-14T16:00:00Z",
            updated_at_utc="2026-12-14T16:00:00Z",
            duration_seconds=0,
        )
    )
    repository.insert_usage_sample(
        UsageSample(
            session_id=session.id,
            sampled_at_utc="2026-12-14T16:01:00Z",
            interval_seconds=60,
            rx_bytes_cumulative=1_000_000,
            tx_bytes_cumulative=500_000,
            rx_delta_bytes=1_000_000,
            tx_delta_bytes=500_000,
            down_mbps=10.4,
            up_mbps=6.7,
        )
    )
    service = _service(repository, clock)
    events: list[int] = []
    service.add_change_listener(lambda: events.append(1))

    day = Period("day", date(2026, 12, 14), TZ)
    before = repository.period_statistics(day, now_utc="2026-12-14T16:05:00Z")
    assert before.session_count == 1
    assert before.rows[0].state == "interrupted"
    assert before.duration_seconds == 300

    session.state = "recovered"
    session.ended_at_utc = "2026-12-14T16:10:00Z"
    session.duration_seconds = 600
    session.updated_at_utc = "2026-12-14T16:10:00Z"
    repository.update_session(session)
    service.notify_statistics_changed()

    assert events == [1]
    after = repository.period_statistics(day)
    assert after.session_count == 1
    assert after.total_bytes == 1_500_000
    assert after.rows[0].state == "recovered"
    assert after.rows[0].ended_at_utc == "2026-12-14T16:10:00Z"
    assert after.duration_seconds == 600


def test_period_navigation_helpers_cover_previous_next_and_today() -> None:
    day = Period("day", date(2026, 12, 14), TZ)
    assert day.previous().key == "day:2026-12-13"
    assert day.next().key == "day:2026-12-15"
    week = Period("week", date(2026, 12, 14), TZ)
    assert week.previous().key == "week:2026-W50"
    assert week.next().key == "week:2026-W52"
    month = Period("month", date(2026, 12, 14), TZ)
    assert month.previous().key == "month:2026-11"
    assert month.next().key == "month:2027-01"
