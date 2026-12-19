"""Unit tests for CSV headers, encoding, units, and value formatting."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from fakes import make_connection, make_session

from mobile_data_monitor.domain.units import bytes_to_gb
from mobile_data_monitor.services.export_service import (
    CSV_HEADERS,
    ExportService,
)

TZ = ZoneInfo("America/New_York")


def test_csv_headers_have_exact_order_and_unit_labels() -> None:
    assert CSV_HEADERS == (
        "scope",
        "period_key",
        "session_id",
        "started_at_local",
        "ended_at_local",
        "duration_hhmmss",
        "duration_seconds",
        "downloaded_gb",
        "uploaded_gb",
        "total_gb",
        "connection_name",
        "connection_type",
        "status",
        "recovery_gap_seconds",
        "suspected_drop_count",
    )
    assert "downloaded_gb" in CSV_HEADERS
    assert "uploaded_gb" in CSV_HEADERS
    assert "duration_hhmmss" in CSV_HEADERS
    assert "duration_seconds" in CSV_HEADERS
    assert "recovery_gap_seconds" in CSV_HEADERS


def test_export_writes_utf8_bom_comma_delimiter_and_lf_line_endings(
    repository, tmp_path
) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T16:00:00Z",
            ended_at_utc="2026-12-14T17:01:01Z",
            created_at_utc="2026-12-14T16:00:00Z",
            updated_at_utc="2026-12-14T17:01:01Z",
            duration_seconds=3661,
            rx_bytes=1_234_000_000,
            tx_bytes=56_000_000,
        )
    )
    destination = tmp_path / "export.csv"
    ExportService(repository, tz=TZ).export(destination)

    raw = destination.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    assert "\r\n" not in text
    assert text.endswith("\n")

    rows = list(csv.reader(io.StringIO(text)))
    assert tuple(rows[0]) == CSV_HEADERS
    assert len(rows[1]) == len(CSV_HEADERS)
    assert len(rows) == 2


def test_decimal_gb_duration_and_local_timestamp_formatting(
    repository, tmp_path
) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T16:00:00Z",
            ended_at_utc="2026-12-14T17:01:01Z",
            created_at_utc="2026-12-14T16:00:00Z",
            updated_at_utc="2026-12-14T17:01:01Z",
            duration_seconds=3661,
            rx_bytes=1_234_000_000,
            tx_bytes=56_000_000,
            recovery_gap_seconds=120,
        )
    )
    destination = tmp_path / "formatted.csv"
    ExportService(repository, tz=TZ).export(destination)
    rows = list(csv.reader(io.StringIO(destination.read_text(encoding="utf-8-sig"))))
    row = dict(zip(CSV_HEADERS, rows[1]))

    assert row["started_at_local"] == "2026-12-14T11:00:00-05:00"
    assert row["ended_at_local"] == "2026-12-14T12:01:01-05:00"
    assert row["duration_hhmmss"] == "01:01:01"
    assert row["duration_seconds"] == "3661"
    assert row["downloaded_gb"] == f"{bytes_to_gb(1_234_000_000):.3f}" == "1.234"
    assert row["uploaded_gb"] == f"{bytes_to_gb(56_000_000):.3f}" == "0.056"
    assert row["total_gb"] == f"{bytes_to_gb(1_290_000_000):.3f}" == "1.290"
    assert row["recovery_gap_seconds"] == "120"
    assert row["scope"] == "session"
    assert row["period_key"] == ""


class _RepositoryStub:
    """Minimal object accepted by ExportService for naming-only tests."""

    def iter_session_summaries(self):
        return iter(())


def test_default_filename_uses_local_export_start_time() -> None:
    service = ExportService(_RepositoryStub(), tz=TZ)
    assert (
        service.default_filename(
            datetime(2026, 12, 14, 21, 23, 55, tzinfo=timezone.utc)
        )
        == "mobile-data-monitor-sessions-20261214-162355.csv"
    )
    assert (
        service.default_filename("2026-12-14T21:23:55Z")
        == "mobile-data-monitor-sessions-20261214-162355.csv"
    )


def test_csv_headers_follow_the_selected_volume_unit() -> None:
    from mobile_data_monitor.services.export_service import CSV_HEADERS, csv_headers

    assert csv_headers() == CSV_HEADERS
    assert csv_headers("GB") == CSV_HEADERS
    megabytes = csv_headers("MB")
    assert megabytes[7:10] == ("downloaded_mb", "uploaded_mb", "total_mb")
    assert megabytes[:7] == CSV_HEADERS[:7]
    assert megabytes[10:] == CSV_HEADERS[10:]
    kilobytes = csv_headers("kb")
    assert kilobytes[7:10] == ("downloaded_kb", "uploaded_kb", "total_kb")
    with pytest.raises(ValueError):
        csv_headers("TB")


def test_export_in_megabytes_uses_matching_headers_and_values(
    repository, tmp_path
) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T16:00:00Z",
            ended_at_utc="2026-12-14T16:10:00Z",
            created_at_utc="2026-12-14T16:00:00Z",
            updated_at_utc="2026-12-14T16:10:00Z",
            duration_seconds=600,
            rx_bytes=1_234_000_000,
            tx_bytes=56_000_000,
        )
    )
    destination = tmp_path / "megabytes.csv"
    service = ExportService(repository, tz=TZ, volume_unit="MB")
    service.export(destination)
    rows = list(csv.reader(io.StringIO(destination.read_text(encoding="utf-8-sig"))))
    assert rows[0][7:10] == ["downloaded_mb", "uploaded_mb", "total_mb"]
    row = dict(zip(rows[0], rows[1]))
    assert row["downloaded_mb"] == "1234.000"
    assert row["uploaded_mb"] == "56.000"
    assert row["total_mb"] == "1290.000"

    service.set_volume_unit("KB")
    assert service.volume_unit == "KB"
