"""US4 integration tests: day/week/month statistics and boundary attribution."""

from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo

from fakes import make_connection, make_session

from mobile_data_monitor.domain.models import (
    SessionGap,
    SpeedDropEvent,
    UsageSample,
)
from mobile_data_monitor.domain.periods import Period

TZ = ZoneInfo("America/New_York")


def _add_session(
    repository,
    connection_id: int,
    *,
    started: str,
    ended: str | None = None,
    state: str = "completed",
    samples: tuple[tuple[str, int, int], ...] = (),
):
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection_id,
            state=state,
            started_at_utc=started,
            ended_at_utc=ended,
            created_at_utc=started,
            updated_at_utc=ended or started,
            duration_seconds=0,
        )
    )
    for sampled_at, rx_delta, tx_delta in samples:
        repository.insert_usage_sample(
            UsageSample(
                session_id=session.id,
                sampled_at_utc=sampled_at,
                interval_seconds=60,
                rx_bytes_cumulative=rx_delta,
                tx_bytes_cumulative=tx_delta,
                rx_delta_bytes=rx_delta,
                tx_delta_bytes=tx_delta,
                down_mbps=10.0,
                up_mbps=2.0,
            )
        )
    return session


def _add_gap(
    repository,
    session_id: int,
    *,
    kind: str,
    started: str,
    ended: str,
    duration: int,
) -> None:
    repository.insert_gap(
        SessionGap(
            session_id=session_id,
            kind=kind,
            started_at_utc=started,
            ended_at_utc=ended,
            duration_seconds=duration,
        )
    )


def _add_drop(
    repository,
    session_id: int,
    connection_id: int,
    started: str,
) -> None:
    repository.insert_speed_drop(
        SpeedDropEvent(
            session_id=session_id,
            connection_id=connection_id,
            direction="down",
            started_at_utc=started,
            observed_mbps=5.0,
            baseline_mbps=40.0,
            cycle_usage_bytes=1_000_000,
            created_at_utc=started,
        )
    )


def test_day_week_month_aggregation_monday_start_and_midnight_attribution(
    repository,
) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    crossing = _add_session(
        repository,
        connection.id,
        started="2026-12-14T04:30:00Z",
        ended="2026-12-14T06:30:00Z",
        samples=(
            # 23:59 local Dec 13 (UTC still Dec 14)
            ("2026-12-14T04:59:00Z", 100_000_000, 10_000_000),
            # 00:00 local Dec 14: start boundary belongs to the new local day
            ("2026-12-14T05:00:00Z", 200_000_000, 20_000_000),
            ("2026-12-14T06:00:00Z", 300_000_000, 30_000_000),
        ),
    )
    same_day = _add_session(
        repository,
        connection.id,
        started="2026-12-14T15:00:00Z",
        ended="2026-12-14T15:20:00Z",
        samples=(("2026-12-14T15:10:00Z", 400_000_000, 40_000_000),),
    )
    # A session interval wholly inside the period but with no sample is not counted.
    _add_session(
        repository,
        connection.id,
        started="2026-12-14T16:00:00Z",
        ended="2026-12-14T16:10:00Z",
    )

    day = repository.period_statistics(Period("day", date(2026, 12, 14), TZ))
    assert day.period_key == "day:2026-12-14"
    assert day.rx_bytes == 900_000_000
    assert day.tx_bytes == 90_000_000
    assert day.total_bytes == 990_000_000
    assert day.session_count == 2
    # 90 min overlap for the crossing session + 20 min for the same-day session.
    assert day.duration_seconds == 5_400 + 1_200
    assert [row.session_id for row in day.rows] == [same_day.id, crossing.id]
    assert day.rows[0].rx_bytes == 400_000_000
    assert day.rows[1].rx_bytes == 500_000_000
    assert day.is_empty is False

    previous_day = repository.period_statistics(Period("day", date(2026, 12, 13), TZ))
    assert previous_day.rx_bytes == 100_000_000
    assert previous_day.tx_bytes == 10_000_000
    assert previous_day.session_count == 1
    # Only 30 minutes of the crossing session overlap the previous local day.
    assert previous_day.duration_seconds == 1_800
    assert previous_day.rows[0].session_id == crossing.id

    week = repository.period_statistics(Period("week", date(2026, 12, 16), TZ))
    assert week.period_key == "week:2026-W51"
    assert week.start_at_utc == "2026-12-14T05:00:00Z"
    assert week.end_at_utc == "2026-12-21T05:00:00Z"
    assert week.rx_bytes == day.rx_bytes
    assert week.session_count == 2
    assert week.duration_seconds == day.duration_seconds

    previous_week = repository.period_statistics(
        Period("week", date(2026, 12, 9), TZ)
    )
    assert previous_week.period_key == "week:2026-W50"
    assert previous_week.rx_bytes == 100_000_000
    assert previous_week.session_count == 1
    assert previous_week.duration_seconds == 1_800

    month = repository.period_statistics(Period("month", date(2026, 12, 1), TZ))
    assert month.period_key == "month:2026-12"
    # Includes the 23:59 local Dec 13 sample from the crossing session.
    assert month.rx_bytes == 1_000_000_000
    assert month.tx_bytes == 100_000_000
    assert month.session_count == 2
    # Whole crossing session (2 h) + same-day session (20 min).
    assert month.duration_seconds == 7_200 + 1_200

    empty = repository.period_statistics(Period("month", date(2027, 1, 1), TZ))
    assert empty.is_empty is True
    assert empty.rx_bytes == 0
    assert empty.tx_bytes == 0
    assert empty.total_bytes == 0
    assert empty.session_count == 0
    assert empty.duration_seconds == 0
    assert empty.rows == ()


def test_duration_excludes_recovery_but_retains_connection_and_suspend_gaps(
    repository,
) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = _add_session(
        repository,
        connection.id,
        started="2026-12-14T05:00:00Z",
        ended="2026-12-14T07:00:00Z",
        samples=(("2026-12-14T05:30:00Z", 500_000_000, 50_000_000),),
    )
    # Fully in period (600 s).
    _add_gap(
        repository,
        session.id,
        kind="recovery",
        started="2026-12-14T05:10:00Z",
        ended="2026-12-14T05:20:00Z",
        duration=600,
    )
    # Crosses the period start: only 300 s are inside this local day.
    _add_gap(
        repository,
        session.id,
        kind="recovery",
        started="2026-12-14T04:50:00Z",
        ended="2026-12-14T05:05:00Z",
        duration=900,
    )
    # Informational gaps stay part of duration.
    _add_gap(
        repository,
        session.id,
        kind="connection",
        started="2026-12-14T05:30:00Z",
        ended="2026-12-14T05:40:00Z",
        duration=600,
    )
    _add_gap(
        repository,
        session.id,
        kind="suspend",
        started="2026-12-14T05:50:00Z",
        ended="2026-12-14T06:00:00Z",
        duration=600,
    )
    _add_gap(
        repository,
        session.id,
        kind="counter_reset",
        started="2026-12-14T06:05:00Z",
        ended="2026-12-14T06:05:00Z",
        duration=0,
    )

    stats = repository.period_statistics(Period("day", date(2026, 12, 14), TZ))
    row = stats.rows[0]
    assert row.recovery_gap_seconds == 900
    assert row.duration_seconds == 7_200 - 900
    assert stats.recovery_gap_seconds == 900
    assert stats.duration_seconds == 6_300


def test_suspected_drops_are_counted_by_in_period_start_time(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = _add_session(
        repository,
        connection.id,
        started="2026-12-14T05:00:00Z",
        ended="2026-12-14T07:00:00Z",
        samples=(("2026-12-14T05:30:00Z", 100_000_000, 10_000_000),),
    )
    _add_drop(repository, session.id, connection.id, "2026-12-14T04:59:59Z")
    _add_drop(repository, session.id, connection.id, "2026-12-14T05:15:00Z")
    _add_drop(repository, session.id, connection.id, "2026-12-15T05:00:00Z")

    stats = repository.period_statistics(Period("day", date(2026, 12, 14), TZ))
    assert stats.drop_count == 1
    assert stats.rows[0].drop_count == 1


def test_open_session_uses_supplied_now_and_zero_usage_is_not_empty(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = _add_session(
        repository,
        connection.id,
        started="2026-12-14T05:00:00Z",
        ended=None,
        state="active",
        samples=(("2026-12-14T05:01:00Z", 0, 0),),
    )
    stats = repository.period_statistics(
        Period("day", date(2026, 12, 14), TZ),
        now_utc="2026-12-14T05:30:00Z",
    )
    assert stats.session_count == 1
    assert stats.rx_bytes == 0
    assert stats.total_bytes == 0
    assert stats.is_empty is False
    assert stats.duration_seconds == 1_800
    assert stats.rows[0].session_id == session.id
    assert stats.rows[0].ended_at_utc is None
    assert stats.rows[0].state == "active"


def test_sql_day_month_and_python_iso_week_aggregation(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = _add_session(
        repository,
        connection.id,
        started="2026-12-14T04:30:00Z",
        ended="2027-01-02T00:00:00Z",
        samples=(
            ("2026-12-14T04:30:00Z", 100, 10),
            ("2026-12-14T05:00:00Z", 200, 20),
            ("2026-12-31T23:59:59Z", 300, 30),
            ("2027-01-01T00:00:00Z", 400, 40),
        ),
    )
    assert session.id is not None

    by_day = repository.aggregate_usage_by_day(
        "2026-12-01T00:00:00Z", "2027-02-01T00:00:00Z"
    )
    assert by_day == {
        "2026-12-14": (300, 30),
        "2026-12-31": (300, 30),
        "2027-01-01": (400, 40),
    }
    by_month = repository.aggregate_usage_by_month(
        "2026-12-01T00:00:00Z", "2027-02-01T00:00:00Z"
    )
    assert by_month == {"2026-12": (600, 60), "2027-01": (400, 40)}
    by_week = repository.aggregate_usage_by_week(
        "2026-12-01T00:00:00Z", "2027-02-01T00:00:00Z", TZ
    )
    # 04:30Z Dec 14 is still Sunday Dec 13 locally -> week 50; 05:00Z -> week 51.
    assert by_week["2026-W50"] == (100, 10)
    assert by_week["2026-W51"] == (200, 20)
    assert by_week["2026-W53"] == (700, 70)
