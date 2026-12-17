"""12-month, 10,000-session statistics benchmark (T129, SC-006)."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fakes import make_connection, make_session

from mobile_data_monitor.domain.periods import Period

TZ = ZoneInfo("America/New_York")


def _seed_year_of_sessions(repository, connection_id: int, count: int = 10_000) -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    span_seconds = 365 * 24 * 3600
    step = span_seconds // count
    session_rows = []
    sample_rows = []
    for index in range(count):
        moment = start + timedelta(seconds=index * step)
        timestamp = moment.isoformat(timespec="seconds").replace("+00:00", "Z")
        ended = (moment + timedelta(minutes=10)).isoformat(timespec="seconds").replace(
            "+00:00", "Z"
        )
        session_rows.append(
            (
                connection_id,
                timestamp,
                ended,
                600,
                12_000_000,
                2_400_000,
                "completed",
                0,
                timestamp,
                ended,
            )
        )
        sample_rows.append(
            (
                index + 1,
                timestamp,
                60,
                12_000_000,
                2_400_000,
                1_000_000,
                200_000,
                1.5,
                0.3,
                None,
            )
        )
    repository.connection.executemany(
        """
        INSERT INTO sessions (
            connection_id, started_at_utc, ended_at_utc, duration_seconds,
            rx_bytes, tx_bytes, state, recovery_gap_seconds,
            created_at_utc, updated_at_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        session_rows,
    )
    repository.connection.executemany(
        """
        INSERT INTO usage_samples (
            session_id, sampled_at_utc, interval_seconds,
            rx_bytes_cumulative, tx_bytes_cumulative,
            rx_delta_bytes, tx_delta_bytes, down_mbps, up_mbps, link_quality
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        sample_rows,
    )
    repository.connection.commit()


def test_day_week_and_month_queries_for_a_year_of_10k_sessions_under_two_seconds(
    repository,
) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    _seed_year_of_sessions(repository, connection.id)
    assert repository.count_sessions() == 10_000

    selected = {
        "day": Period("day", date(2026, 6, 15), TZ),
        "week": Period("week", date(2026, 6, 15), TZ),
        "month": Period("month", date(2026, 6, 15), TZ),
    }
    for kind, period in selected.items():
        started = time.perf_counter()
        stats = repository.period_statistics(period)
        elapsed = time.perf_counter() - started
        assert elapsed < 2.0, f"{kind} statistics took {elapsed:.3f}s"
        assert stats.session_count > 0
        assert stats.rx_bytes > 0
        assert stats.duration_seconds > 0

    # The full-history first page stays bounded regardless of history size.
    started = time.perf_counter()
    page = repository.list_session_summaries(limit=50)
    elapsed = time.perf_counter() - started
    assert len(page) == 50
    assert elapsed < 2.0
