"""US4/US5 UI tests: statistics cards, navigation, refresh, and CSV export status."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from fakes import (
    FakeClock,
    FakeTrafficSource,
    make_connection,
    make_session,
)

from mobile_data_monitor.domain.models import UsageSample
from mobile_data_monitor.services.session_service import SessionService

TZ = ZoneInfo("America/New_York")


def _seed_session(repository) -> int:
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T16:00:00Z",
            ended_at_utc="2026-12-14T16:10:00Z",
            created_at_utc="2026-12-14T16:00:00Z",
            updated_at_utc="2026-12-14T16:10:00Z",
            duration_seconds=600,
            rx_bytes=1_500_000_000,
            tx_bytes=500_000_000,
        )
    )
    repository.insert_usage_sample(
        UsageSample(
            session_id=session.id,
            sampled_at_utc="2026-12-14T16:10:00Z",
            interval_seconds=600,
            rx_bytes_cumulative=1_500_000_000,
            tx_bytes_cumulative=500_000_000,
            rx_delta_bytes=1_500_000_000,
            tx_delta_bytes=500_000_000,
            down_mbps=20.0,
            up_mbps=6.7,
        )
    )
    return session.id


@pytest.mark.xvfb
def test_statistics_cards_period_navigation_and_empty_state(repository, gtk) -> None:
    from mobile_data_monitor.ui.history_view import HistoryView

    now = datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc)
    view = HistoryView(repository, timezone=TZ, now_provider=lambda: now)

    assert view.current_period.key == "day:2026-12-14"
    assert view.stats_values["downloaded"].get_text() == "0.000 GB"
    assert view.stats_values["uploaded"].get_text() == "0.000 GB"
    assert view.stats_values["total"].get_text() == "0.000 GB"
    assert view.stats_values["sessions"].get_text() == "0"
    assert view.stats_values["duration"].get_text() == "00:00:00"
    assert view.stats_values["drops"].get_text() == "0"
    assert view.stats_empty_label.get_visible() is True

    _seed_session(repository)
    view.reload()
    assert view.stats_values["downloaded"].get_text() == "1.500 GB"
    assert view.stats_values["uploaded"].get_text() == "0.500 GB"
    assert view.stats_values["total"].get_text() == "2.000 GB"
    assert view.stats_values["sessions"].get_text() == "1"
    assert view.stats_values["duration"].get_text() == "00:10:00"
    assert view.stats_empty_label.get_visible() is False

    assert view.next_period().key == "day:2026-12-15"
    assert view.stats_values["total"].get_text() == "0.000 GB"
    assert view.stats_empty_label.get_visible() is True

    assert view.previous_period().key == "day:2026-12-14"
    assert view.stats_values["total"].get_text() == "2.000 GB"

    assert view.select_kind("week").key == "week:2026-W51"
    assert view.kind_buttons["week"].get_active() is True
    assert view.stats_values["total"].get_text() == "2.000 GB"
    assert "Week 51" in view.period_label.get_text()

    assert view.select_kind("month").key == "month:2026-12"
    assert view.stats_values["total"].get_text() == "2.000 GB"
    assert view.previous_period().key == "month:2026-11"
    assert view.stats_values["sessions"].get_text() == "0"
    assert view.today_period().key == "month:2026-12"


@pytest.mark.xvfb
def test_statistics_refresh_follows_stop_and_delete(tmp_database_path, gtk) -> None:
    from mobile_data_monitor.services.repository import initialize_database
    from mobile_data_monitor.ui.history_view import HistoryView

    clock = FakeClock()
    repository = initialize_database(tmp_database_path)
    try:
        connection = repository.insert_connection(make_connection(id=None))
        service = SessionService(
            repository,
            FakeTrafficSource(
                clock=clock,
                initial_rx=0,
                initial_tx=0,
                rx_step=250_000_000,
                tx_step=125_000_000,
            ),
            clock,
        )
        view = HistoryView(
            repository,
            service,
            timezone=TZ,
            now_provider=clock.wall_time,
        )
        assert view.stats_values["sessions"].get_text() == "0"

        snapshot = service.start(connection)
        clock.advance(5)
        service.tick()
        service.stop()
        assert view.stats_values["sessions"].get_text() == "1"
        assert view.stats_values["total"].get_text() == "0.375 GB"

        assert service.delete_session(snapshot.session_id, confirmed=True) is True
        assert view.stats_values["sessions"].get_text() == "0"
        assert view.stats_values["total"].get_text() == "0.000 GB"
    finally:
        repository.close()


@pytest.mark.xvfb
def test_export_to_path_success_overwrite_and_failure_status(
    repository, tmp_path, gtk
) -> None:
    from mobile_data_monitor.ui.history_view import HistoryView

    now = datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc)
    view = HistoryView(repository, timezone=TZ, now_provider=lambda: now)
    _seed_session(repository)
    view.reload()

    destination = tmp_path / "ui-export.csv"
    result = view.export_to_path(destination, period=view.current_period)
    assert result is not None
    assert result.row_count == 1
    assert "Exported 1 session(s)" in view.export_status.get_text()
    assert destination.exists()

    rows = list(csv.reader(io.StringIO(destination.read_text(encoding="utf-8-sig"))))
    assert rows[0][0] == "scope"
    assert rows[1][0] == "period"
    assert rows[1][1] == "day:2026-12-14"

    # Existing destination requires confirmation; cancelling leaves the status explicit.
    assert (
        view.export_to_path(
            destination,
            period=view.current_period,
            confirm_overwrite=lambda _path: False,
        )
        is None
    )
    assert "cancelled" in view.export_status.get_text().lower()
    assert (
        view.export_to_path(
            destination,
            period=view.current_period,
            confirm_overwrite=lambda _path: True,
        )
        is not None
    )

    # Full-history export writes a session-scope row.
    full_destination = tmp_path / "ui-full.csv"
    full_result = view.export_to_path(full_destination, period=None)
    assert full_result is not None
    assert full_result.scope == "session"
    full_rows = list(
        csv.reader(io.StringIO(full_destination.read_text(encoding="utf-8-sig")))
    )
    assert full_rows[1][0] == "session"
    assert full_rows[1][1] == ""

    # A destination under a missing directory reports the path and failure inline.
    bad_destination = tmp_path / "missing-dir" / "export.csv"
    assert view.export_to_path(bad_destination, period=view.current_period) is None
    status = view.export_status.get_text()
    assert "Export failed" in status
    assert str(bad_destination) in status
