"""Gap kinds: persistence, durations, and statistics attribution (T146)."""

from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo

from fakes import make_connection, make_session

from mobile_data_monitor.domain.models import SessionGap, UsageSample
from mobile_data_monitor.domain.periods import Period

TZ = ZoneInfo("America/New_York")


def _gap(repository, session_id, kind, started, ended, duration):
    return repository.insert_gap(
        SessionGap(
            session_id=session_id,
            kind=kind,
            started_at_utc=started,
            ended_at_utc=ended,
            duration_seconds=duration,
            note=f"{kind} test gap",
        )
    )


def test_all_gap_kinds_persist_with_matching_durations(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T05:00:00Z",
            ended_at_utc="2026-12-14T07:00:00Z",
            created_at_utc="2026-12-14T05:00:00Z",
            updated_at_utc="2026-12-14T07:00:00Z",
        )
    )
    _gap(
        repository,
        session.id,
        "connection",
        "2026-12-14T05:10:00Z",
        "2026-12-14T05:20:00Z",
        600,
    )
    _gap(
        repository,
        session.id,
        "recovery",
        "2026-12-14T05:30:00Z",
        "2026-12-14T05:40:00Z",
        600,
    )
    _gap(
        repository,
        session.id,
        "suspend",
        "2026-12-14T05:50:00Z",
        "2026-12-14T06:00:00Z",
        600,
    )
    _gap(
        repository,
        session.id,
        "counter_reset",
        "2026-12-14T06:05:00Z",
        "2026-12-14T06:05:00Z",
        0,
    )
    repository.insert_usage_sample(
        UsageSample(
            session_id=session.id,
            sampled_at_utc="2026-12-14T06:30:00Z",
            interval_seconds=60,
            rx_bytes_cumulative=1_000_000,
            tx_bytes_cumulative=200_000,
            rx_delta_bytes=1_000_000,
            tx_delta_bytes=200_000,
            down_mbps=1.0,
            up_mbps=0.2,
        )
    )

    gaps = repository.list_gaps(session.id)
    assert [gap.kind for gap in gaps] == [
        "connection",
        "recovery",
        "suspend",
        "counter_reset",
    ]
    for gap in gaps:
        from mobile_data_monitor.domain.units import parse_utc

        timestamp_duration = (
            parse_utc(gap.ended_at_utc) - parse_utc(gap.started_at_utc)
        ).total_seconds()
        assert abs(timestamp_duration - gap.duration_seconds) <= 1
        assert gap.ended_at_utc >= gap.started_at_utc
    reset = gaps[-1]
    assert reset.duration_seconds == 0
    assert reset.started_at_utc == reset.ended_at_utc

    stats = repository.period_statistics(Period("day", date(2026, 12, 14), TZ))
    row = stats.rows[0]
    # Two hours of wall-clock duration minus only the 10-minute recovery gap:
    # connection and suspend gaps remain part of duration.
    assert row.duration_seconds == 7_200 - 600
    assert row.recovery_gap_seconds == 600
    assert row.rx_bytes == 1_000_000
    assert stats.duration_seconds == 6_600
