"""Period boundary attribution for samples and filtered CSV (T153)."""

from __future__ import annotations

import csv
import io
from datetime import date
from zoneinfo import ZoneInfo

from fakes import make_connection, make_session

from mobile_data_monitor.domain.models import UsageSample
from mobile_data_monitor.domain.periods import Period
from mobile_data_monitor.services.export_service import CSV_HEADERS, ExportService

TZ = ZoneInfo("America/New_York")


def _session(repository, connection_id, started, ended):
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


def _sample(repository, session_id, sampled_at, rx, tx) -> None:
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


def test_sample_at_midnight_is_attributed_to_its_sampled_at_period(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = _session(
        repository,
        connection.id,
        "2026-12-14T04:00:00Z",
        "2026-12-14T06:00:00Z",
    )
    # 23:59 local Dec 13 and 00:00 local Dec 14. A sample that spans midnight is
    # attributed by its sampled_at_utc timestamp, not split.
    _sample(repository, session.id, "2026-12-14T04:59:59Z", 100, 10)
    _sample(repository, session.id, "2026-12-14T05:00:00Z", 200, 20)

    dec_13 = repository.period_statistics(Period("day", date(2026, 12, 13), TZ))
    dec_14 = repository.period_statistics(Period("day", date(2026, 12, 14), TZ))
    assert (dec_13.rx_bytes, dec_13.tx_bytes) == (100, 10)
    assert (dec_14.rx_bytes, dec_14.tx_bytes) == (200, 20)
    assert dec_13.session_count == dec_14.session_count == 1


def test_session_crossing_month_boundary_sums_and_exports_match(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = _session(
        repository,
        connection.id,
        "2026-12-31T23:00:00Z",
        "2027-01-01T10:00:00Z",
    )
    # Local New York: Dec 31 23:30, Jan 1 00:30, Jan 1 04:00.
    _sample(repository, session.id, "2027-01-01T04:30:00Z", 1_000_000_000, 100_000_000)
    _sample(repository, session.id, "2027-01-01T05:30:00Z", 2_000_000_000, 200_000_000)
    _sample(repository, session.id, "2027-01-01T09:00:00Z", 3_000_000_000, 300_000_000)

    december = repository.period_statistics(Period("month", date(2026, 12, 15), TZ))
    january = repository.period_statistics(Period("month", date(2027, 1, 15), TZ))
    assert december.rx_bytes == 1_000_000_000
    assert january.rx_bytes == 5_000_000_000
    assert december.session_count == january.session_count == 1
    # December overlap runs from the session start to local midnight (6 h);
    # January overlap runs from local midnight to the session end (5 h).
    assert december.duration_seconds == 21_600
    assert january.duration_seconds == 18_000

    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "january.csv"
        ExportService(repository, tz=TZ).export(path, period=Period("month", date(2027, 1, 15), TZ))
        rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    exported = [dict(zip(CSV_HEADERS, row)) for row in rows[1:]]
    assert len(exported) == 1
    assert exported[0]["period_key"] == "month:2027-01"
    assert exported[0]["downloaded_gb"] == "5.000"
    assert int(exported[0]["duration_seconds"]) == january.duration_seconds
