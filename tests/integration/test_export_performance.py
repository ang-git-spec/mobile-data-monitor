"""US5 performance test: exporting 12 months of history stays under 5 seconds."""

from __future__ import annotations

import time
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from fakes import make_connection, make_session

from mobile_data_monitor.domain.periods import Period
from mobile_data_monitor.services.export_service import ExportService

TZ = ZoneInfo("America/New_York")


def test_twelve_month_filtered_and_full_history_exports_under_five_seconds(
    repository, tmp_path
) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    start_day = date(2026, 1, 1)
    sample_rows: list[tuple[object, ...]] = []
    for offset in range(365):
        day = start_day + timedelta(days=offset)
        date_text = day.isoformat()
        session = repository.insert_session(
            make_session(
                id=None,
                connection_id=connection.id,
                state="completed",
                started_at_utc=f"{date_text}T12:00:00Z",
                ended_at_utc=f"{date_text}T12:12:00Z",
                created_at_utc=f"{date_text}T12:00:00Z",
                updated_at_utc=f"{date_text}T12:12:00Z",
                duration_seconds=720,
                rx_bytes=12_000_000,
                tx_bytes=2_400_000,
            )
        )
        for sample_index in range(1, 13):
            sampled_at = f"{date_text}T12:{sample_index:02d}:00Z"
            sample_rows.append(
                (
                    session.id,
                    sampled_at,
                    60,
                    sample_index * 1_000_000,
                    sample_index * 200_000,
                    1_000_000,
                    200_000,
                    1.5,
                    0.3,
                    None,
                )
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

    service = ExportService(repository, tz=TZ)
    full_path = tmp_path / "full-year.csv"
    started = time.perf_counter()
    full_result = service.export(full_path)
    full_elapsed = time.perf_counter() - started
    assert full_result.row_count == 365
    assert full_elapsed < 5.0

    month_path = tmp_path / "december.csv"
    started = time.perf_counter()
    month_result = service.export(
        month_path, period=Period("month", date(2026, 12, 1), TZ)
    )
    month_elapsed = time.perf_counter() - started
    assert month_result.row_count == 31
    assert month_elapsed < 5.0
