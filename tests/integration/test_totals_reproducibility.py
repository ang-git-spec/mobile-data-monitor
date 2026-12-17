"""Totals reproducibility: sessions equal the persisted sample counters (T138).

Recomputes each completed session's bytes from ``usage_samples`` and compares them
with the session row, the statistics query, and the filtered CSV after reopening the
database. Gap intervals carry no samples, so they explain any residual wall-clock
time without changing byte totals.
"""

from __future__ import annotations

import csv
import io
from zoneinfo import ZoneInfo

from fakes import FakeClock, FakeTrafficSource, make_connection

from mobile_data_monitor.domain.periods import period_for
from mobile_data_monitor.services.export_service import CSV_HEADERS, ExportService
from mobile_data_monitor.services.repository import initialize_database
from mobile_data_monitor.services.session_service import SessionService

TZ = ZoneInfo("America/New_York")


def _run_session(repository, clock: FakeClock, connection, seconds: int):
    service = SessionService(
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
    started = service.start(connection)
    for _ in range(seconds):
        clock.advance(1)
        service.tick()
    service.stop()
    return started.session_id


def test_completed_sessions_recompute_from_samples_after_reopen(tmp_path) -> None:
    database = tmp_path / "mobile-data-monitor" / "mobile-data-monitor.sqlite3"
    clock = FakeClock()
    repository = initialize_database(database)
    connection = repository.insert_connection(make_connection(id=None))
    session_ids = [
        _run_session(repository, clock, connection, 65),
        _run_session(repository, clock, connection, 130),
        _run_session(repository, clock, connection, 61),
    ]
    repository.close()

    reopened = initialize_database(database)
    try:
        for session_id in session_ids:
            session = reopened.get_session(session_id)
            samples = reopened.list_usage_samples(session_id)
            assert samples
            assert session.state == "completed"
            assert sum(sample.rx_delta_bytes for sample in samples) == session.rx_bytes
            assert sum(sample.tx_delta_bytes for sample in samples) == session.tx_bytes
            last = samples[-1]
            assert last.rx_bytes_cumulative == session.rx_bytes
            assert last.tx_bytes_cumulative == session.tx_bytes

            # Gap intervals explain wall-clock time without carrying bytes.
            gaps = reopened.list_gaps(session_id)
            assert all(gap.duration_seconds >= 0 for gap in gaps)

        period = period_for("2026-12-14T16:30:00Z", "day", TZ)
        stats = reopened.period_statistics(period)
        assert stats.rx_bytes == sum(
            reopened.get_session(session_id).rx_bytes for session_id in session_ids
        )
        assert stats.tx_bytes == sum(
            reopened.get_session(session_id).tx_bytes for session_id in session_ids
        )

        destination = tmp_path / "reproducibility.csv"
        ExportService(reopened, tz=TZ).export(destination, period=period)
        rows = list(
            csv.reader(io.StringIO(destination.read_text(encoding="utf-8-sig")))
        )
        assert tuple(rows[0]) == CSV_HEADERS
        exported = [dict(zip(CSV_HEADERS, row)) for row in rows[1:]]
        assert sum(int(row["duration_seconds"]) for row in exported) == (
            stats.duration_seconds
        )
        assert sum(float(row["total_gb"]) for row in exported) == round(
            stats.total_bytes / 1_000_000_000, 3
        )
    finally:
        reopened.close()
