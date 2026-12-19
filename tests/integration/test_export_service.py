"""US5 integration tests: filtered/full CSV export, atomicity, and immutability."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from fakes import make_connection, make_session

from mobile_data_monitor.domain.models import (
    SessionGap,
    SpeedDropEvent,
    UsageSample,
)
from mobile_data_monitor.domain.periods import Period
from mobile_data_monitor.domain.units import bytes_to_gb, format_local_iso
from mobile_data_monitor.services.export_service import (
    CSV_HEADERS,
    ExportCancelled,
    ExportDestinationExists,
    ExportError,
    ExportService,
)

TZ = ZoneInfo("America/New_York")


def _add_session(
    repository,
    connection_id: int,
    *,
    started: str,
    ended: str | None = None,
    state: str = "completed",
    samples: tuple[tuple[str, int, int], ...] = (),
    rx_bytes: int = 0,
    tx_bytes: int = 0,
    duration_seconds: int = 0,
    recovery_gap_seconds: int = 0,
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
            duration_seconds=duration_seconds,
            rx_bytes=rx_bytes,
            tx_bytes=tx_bytes,
            recovery_gap_seconds=recovery_gap_seconds,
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


def _add_drop(repository, session_id: int, connection_id: int, started: str) -> None:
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


def _read_csv(path):
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    assert "\r\n" not in text
    assert text.endswith("\n")
    return list(csv.reader(io.StringIO(text)))


def _seed_crossing_and_same_day(repository) -> dict[str, object]:
    connection = repository.insert_connection(make_connection(id=None))
    crossing = _add_session(
        repository,
        connection.id,
        started="2026-12-14T04:30:00Z",
        ended="2026-12-14T06:30:00Z",
        samples=(
            ("2026-12-14T04:59:00Z", 9_000_000_000, 80_000_000),
            ("2026-12-14T05:00:00Z", 1_234_000_000, 56_000_000),
            ("2026-12-14T06:00:00Z", 500_000_000, 44_000_000),
        ),
        rx_bytes=10_734_000_000,
        tx_bytes=180_000_000,
        duration_seconds=7_200,
        recovery_gap_seconds=600,
    )
    _add_gap(
        repository,
        crossing.id,
        kind="recovery",
        started="2026-12-14T05:10:00Z",
        ended="2026-12-14T05:20:00Z",
        duration=600,
    )
    _add_gap(
        repository,
        crossing.id,
        kind="connection",
        started="2026-12-14T05:30:00Z",
        ended="2026-12-14T05:40:00Z",
        duration=600,
    )
    _add_gap(
        repository,
        crossing.id,
        kind="suspend",
        started="2026-12-14T05:50:00Z",
        ended="2026-12-14T06:00:00Z",
        duration=600,
    )
    _add_drop(repository, crossing.id, connection.id, "2026-12-14T04:00:00Z")
    _add_drop(repository, crossing.id, connection.id, "2026-12-14T05:15:00Z")

    same_day = _add_session(
        repository,
        connection.id,
        started="2026-12-14T15:00:00Z",
        ended="2026-12-14T15:20:00Z",
        samples=(("2026-12-14T15:10:00Z", 500_000_000, 20_000_000),),
        rx_bytes=500_000_000,
        tx_bytes=20_000_000,
        duration_seconds=1_200,
    )
    return {
        "connection": connection,
        "crossing": crossing,
        "same_day": same_day,
    }


def test_filtered_export_uses_period_values_and_sums_to_period_totals(
    repository, tmp_path
) -> None:
    seeded = _seed_crossing_and_same_day(repository)
    crossing = seeded["crossing"]
    same_day = seeded["same_day"]
    period = Period("day", date(2026, 12, 14), TZ)
    stats = repository.period_statistics(period)
    service = ExportService(repository, tz=TZ)

    destination = tmp_path / "filtered.csv"
    result = service.export(destination, period=period)

    assert result.path == destination
    assert result.scope == "period"
    assert result.row_count == 2
    assert result.empty is False

    rows = _read_csv(destination)
    assert tuple(rows[0]) == CSV_HEADERS
    assert len(rows) == 3
    by_id = {int(row[2]): dict(zip(CSV_HEADERS, row)) for row in rows[1:]}
    assert [int(row[2]) for row in rows[1:]] == [same_day.id, crossing.id]

    crossing_row = by_id[crossing.id]
    assert crossing_row["scope"] == "period"
    assert crossing_row["period_key"] == "day:2026-12-14"
    assert crossing_row["started_at_local"] == "2026-12-13T23:30:00-05:00"
    assert crossing_row["ended_at_local"] == "2026-12-14T01:30:00-05:00"
    # 90 min overlap minus 10 min recovery gap; connection/suspend gaps stay counted.
    assert crossing_row["duration_seconds"] == "4800"
    assert crossing_row["duration_hhmmss"] == "01:20:00"
    assert crossing_row["downloaded_gb"] == "1.734"
    assert crossing_row["uploaded_gb"] == "0.100"
    assert crossing_row["total_gb"] == "1.834"
    assert crossing_row["connection_name"] == "Phone hotspot"
    assert crossing_row["connection_type"] == "wifi"
    assert crossing_row["status"] == "completed"
    assert crossing_row["recovery_gap_seconds"] == "600"
    assert crossing_row["suspected_drop_count"] == "1"

    same_row = by_id[same_day.id]
    assert same_row["started_at_local"] == "2026-12-14T10:00:00-05:00"
    assert same_row["ended_at_local"] == "2026-12-14T10:20:00-05:00"
    assert same_row["duration_seconds"] == "1200"
    assert same_row["duration_hhmmss"] == "00:20:00"
    assert same_row["downloaded_gb"] == "0.500"
    assert same_row["uploaded_gb"] == "0.020"
    assert same_row["total_gb"] == "0.520"
    assert same_row["suspected_drop_count"] == "0"

    # Summing exported rows equals the period totals shown by the statistics query.
    assert sum(Decimal(by_id[i]["downloaded_gb"]) for i in by_id) == Decimal(
        f"{bytes_to_gb(stats.rx_bytes):.3f}"
    )
    assert sum(Decimal(by_id[i]["uploaded_gb"]) for i in by_id) == Decimal(
        f"{bytes_to_gb(stats.tx_bytes):.3f}"
    )
    assert sum(Decimal(by_id[i]["total_gb"]) for i in by_id) == Decimal(
        f"{bytes_to_gb(stats.total_bytes):.3f}"
    )
    assert sum(int(by_id[i]["duration_seconds"]) for i in by_id) == stats.duration_seconds
    assert sum(int(by_id[i]["suspected_drop_count"]) for i in by_id) == stats.drop_count

    # The same session in full-history mode carries whole-session values.
    full_destination = tmp_path / "full.csv"
    full_service = ExportService(repository, tz=TZ)
    full_result = full_service.export(full_destination)
    full_rows = _read_csv(full_destination)
    full_by_id = {
        int(row[2]): dict(zip(CSV_HEADERS, row)) for row in full_rows[1:]
    }
    whole = full_by_id[crossing.id]
    assert full_result.scope == "session"
    assert whole["scope"] == "session"
    assert whole["period_key"] == ""
    assert whole["duration_seconds"] == "7200"
    assert whole["duration_hhmmss"] == "02:00:00"
    assert whole["downloaded_gb"] == "10.734"
    assert whole["uploaded_gb"] == "0.180"
    assert whole["total_gb"] == "10.914"
    assert whole["recovery_gap_seconds"] == "600"
    assert whole["suspected_drop_count"] == "2"


def test_full_history_exports_all_states_and_open_sessions_have_empty_end(
    repository, tmp_path
) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    completed = _add_session(
        repository,
        connection.id,
        started="2026-12-10T10:00:00Z",
        ended="2026-12-10T10:10:00Z",
        state="completed",
        rx_bytes=1_000_000_000,
        tx_bytes=250_000_000,
        duration_seconds=600,
    )
    recovered = _add_session(
        repository,
        connection.id,
        started="2026-12-11T10:00:00Z",
        ended="2026-12-11T10:10:00Z",
        state="recovered",
        rx_bytes=500_000_000,
        tx_bytes=100_000_000,
        duration_seconds=480,
        recovery_gap_seconds=120,
    )
    active = _add_session(
        repository,
        connection.id,
        started="2026-12-12T10:00:00Z",
        ended=None,
        state="active",
        rx_bytes=250_000_000,
        tx_bytes=50_000_000,
        duration_seconds=300,
    )
    service = ExportService(repository, tz=TZ)

    active_path = tmp_path / "active.csv"
    result = service.export(active_path)
    rows = _read_csv(active_path)
    assert result.row_count == 3
    by_id = {int(row[2]): dict(zip(CSV_HEADERS, row)) for row in rows[1:]}
    # Reverse chronological order.
    assert [int(row[2]) for row in rows[1:]] == [
        active.id,
        recovered.id,
        completed.id,
    ]
    assert by_id[completed.id]["status"] == "completed"
    assert by_id[completed.id]["ended_at_local"] == "2026-12-10T05:10:00-05:00"
    assert by_id[recovered.id]["status"] == "recovered"
    assert by_id[recovered.id]["recovery_gap_seconds"] == "120"
    assert by_id[recovered.id]["duration_seconds"] == "480"
    assert by_id[active.id]["status"] == "active"
    assert by_id[active.id]["ended_at_local"] == ""
    assert by_id[active.id]["duration_seconds"] == "300"
    assert all(row["scope"] == "session" for row in by_id.values())
    assert all(row["period_key"] == "" for row in by_id.values())

    # Replace the active session with an interrupted open session to cover the fourth state.
    repository.delete_session(active.id)
    interrupted = _add_session(
        repository,
        connection.id,
        started="2026-12-12T11:00:00Z",
        ended=None,
        state="interrupted",
        rx_bytes=100_000_000,
        tx_bytes=10_000_000,
        duration_seconds=60,
    )
    interrupted_path = tmp_path / "interrupted.csv"
    service.export(interrupted_path)
    interrupted_rows = _read_csv(interrupted_path)
    interrupted_by_id = {
        int(row[2]): dict(zip(CSV_HEADERS, row)) for row in interrupted_rows[1:]
    }
    assert interrupted_by_id[interrupted.id]["status"] == "interrupted"
    assert interrupted_by_id[interrupted.id]["ended_at_local"] == ""


def test_overwrite_requires_confirmation_and_replaces_atomically(
    repository, tmp_path
) -> None:
    _seed_crossing_and_same_day(repository)
    service = ExportService(repository, tz=TZ)
    destination = tmp_path / "export.csv"
    destination.write_text("old content", encoding="utf-8")
    period = Period("day", date(2026, 12, 14), TZ)

    with pytest.raises(ExportDestinationExists):
        service.export(destination, period=period, overwrite=False)
    assert destination.read_text(encoding="utf-8") == "old content"
    assert list(tmp_path.glob("*.tmp")) == []

    result = service.export(destination, period=period, overwrite=True)
    assert result.row_count == 2
    assert destination.read_bytes().startswith(b"\xef\xbb\xbf")
    assert destination.read_text(encoding="utf-8-sig") != "old content"
    assert list(tmp_path.glob("*.tmp")) == []


def test_simulated_replace_failure_cleans_temp_and_preserves_destination(
    repository, tmp_path, monkeypatch
) -> None:
    _seed_crossing_and_same_day(repository)
    service = ExportService(repository, tz=TZ)
    destination = tmp_path / "existing.csv"
    destination.write_text("keep me", encoding="utf-8")

    def fail_replace(_source, _destination):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(
        "mobile_data_monitor.services.export_service.os.replace", fail_replace
    )
    with pytest.raises(ExportError):
        service.export(destination, overwrite=True)

    assert destination.read_text(encoding="utf-8") == "keep me"
    assert [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


def test_simulated_fsync_failure_cleans_temp_and_leaves_no_partial_file(
    repository, tmp_path, monkeypatch
) -> None:
    _seed_crossing_and_same_day(repository)
    service = ExportService(repository, tz=TZ)
    destination = tmp_path / "new-export.csv"

    def fail_fsync(_descriptor):
        raise OSError("No space left on device")

    monkeypatch.setattr(
        "mobile_data_monitor.services.export_service.os.fsync", fail_fsync
    )
    with pytest.raises(ExportError):
        service.export(destination)

    assert destination.exists() is False
    assert [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


def test_export_does_not_mutate_database_and_empty_period_writes_headers_only(
    repository, tmp_path
) -> None:
    _seed_crossing_and_same_day(repository)
    before = {
        "connections": repository.list_connections(),
        "sessions": repository.list_sessions(limit=100),
        "samples": {
            session_id: repository.list_usage_samples(session_id)
            for session_id in (s.id for s in repository.list_sessions(limit=100))
        },
        "gaps": {
            session_id: repository.list_gaps(session_id)
            for session_id in (s.id for s in repository.list_sessions(limit=100))
        },
        "drops": repository.list_speed_drops(),
    }
    service = ExportService(repository, tz=TZ)

    service.export(tmp_path / "filtered.csv", period=Period("day", date(2026, 1, 1), TZ))
    service.export(tmp_path / "history.csv")
    service.export(
        tmp_path / "history-overwrite.csv",
        period=Period("day", date(2026, 1, 1), TZ),
    )

    after = {
        "connections": repository.list_connections(),
        "sessions": repository.list_sessions(limit=100),
        "samples": {
            session_id: repository.list_usage_samples(session_id)
            for session_id in (s.id for s in repository.list_sessions(limit=100))
        },
        "gaps": {
            session_id: repository.list_gaps(session_id)
            for session_id in (s.id for s in repository.list_sessions(limit=100))
        },
        "drops": repository.list_speed_drops(),
    }
    assert after == before

    empty_rows = _read_csv(tmp_path / "filtered.csv")
    assert empty_rows == [list(CSV_HEADERS)]


def test_progress_reporting_cancellation_and_default_filename(
    repository, tmp_path
) -> None:
    _seed_crossing_and_same_day(repository)
    service = ExportService(repository, tz=TZ)
    assert (
        service.default_filename(
            datetime(2026, 12, 14, 21, 23, 55, tzinfo=timezone.utc)
        )
        == "mobile-data-monitor-sessions-20261214-162355.csv"
    )

    seen: list[int] = []
    result = service.export(
        tmp_path / "progress.csv", progress=lambda count: seen.append(count) or True
    )
    assert result.row_count == 2
    assert seen[-1] == 2

    cancelled_path = tmp_path / "cancelled.csv"
    with pytest.raises(ExportCancelled):
        service.export(cancelled_path, cancel=lambda: True)
    assert cancelled_path.exists() is False
    assert [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []

    rejected_path = tmp_path / "rejected.csv"
    with pytest.raises(ExportCancelled):
        service.export(rejected_path, progress=lambda _count: False)
    assert rejected_path.exists() is False


def test_volume_unit_applies_to_period_and_full_history_exports(
    repository, tmp_path
) -> None:
    _seed_crossing_and_same_day(repository)
    period = Period("day", date(2026, 12, 14), TZ)
    service = ExportService(repository, tz=TZ, volume_unit="MB")

    period_path = tmp_path / "period-mb.csv"
    service.export(period_path, period=period)
    rows = _read_csv(period_path)
    assert rows[0][7:10] == ["downloaded_mb", "uploaded_mb", "total_mb"]
    by_id = {int(row[2]): dict(zip(rows[0], row)) for row in rows[1:]}
    crossing = next(
        row for row in by_id.values() if row["duration_seconds"] == "4800"
    )
    assert crossing["downloaded_mb"] == "1734.000"
    assert crossing["uploaded_mb"] == "100.000"
    assert crossing["total_mb"] == "1834.000"

    service.set_volume_unit("KB")
    assert service.volume_unit == "KB"
    history_path = tmp_path / "history-kb.csv"
    service.export(history_path)
    rows = _read_csv(history_path)
    assert rows[0][7:10] == ["downloaded_kb", "uploaded_kb", "total_kb"]
    by_id = {int(row[2]): dict(zip(rows[0], row)) for row in rows[1:]}
    crossing = next(
        row for row in by_id.values() if row["duration_seconds"] == "7200"
    )
    assert crossing["downloaded_kb"] == "10734000.000"
    assert crossing["uploaded_kb"] == "180000.000"
    assert crossing["total_kb"] == "10914000.000"


def test_export_window_and_connection_filters_select_matching_rows(
    repository, tmp_path
) -> None:
    seeded = _seed_crossing_and_same_day(repository)
    period = Period("day", date(2026, 12, 14), TZ)
    service = ExportService(repository, tz=TZ)
    connection_id = seeded["connection"].id

    destination = tmp_path / "connection.csv"
    result = service.export(destination, period=period, connection_id=connection_id)
    assert result.row_count == 2
    assert result.scope == "period"

    empty = tmp_path / "empty.csv"
    result = service.export(empty, period=period, connection_id=999)
    assert result.row_count == 0
    assert _read_csv(empty) == [list(CSV_HEADERS)]

    windowed = tmp_path / "windowed.csv"
    result = service.export(
        windowed,
        start_at_utc="2026-12-14T15:00:00Z",
        end_at_utc="2026-12-14T16:00:00Z",
        period_key="range:test",
    )
    rows = _read_csv(windowed)
    assert result.row_count == 1
    assert rows[0][1] == "period_key"
    assert rows[1][1] == "range:test"
    assert int(rows[1][2]) == seeded["same_day"].id

    # Full-history exports ignore the connection filter entirely.
    full = tmp_path / "full.csv"
    result = service.export(full, connection_id=999)
    assert result.row_count == 2
    assert result.scope == "session"
