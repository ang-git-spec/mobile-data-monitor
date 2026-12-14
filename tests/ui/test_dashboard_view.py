"""Optional GTK smoke test; skipped cleanly without a display."""

from __future__ import annotations

import pytest

from mobile_data_monitor.services.session_service import LiveSnapshot

pytestmark = pytest.mark.xvfb


def test_dashboard_empty_error_and_live_states(gtk) -> None:
    from mobile_data_monitor.ui.dashboard_view import DashboardView

    view = DashboardView()

    view.set_connection_name(None)
    assert view.empty_label.get_visible() is True
    assert "No hotspot is designated yet" in view.empty_label.get_text()

    view.set_error("Traffic counters are unavailable (interface_missing).")
    assert view.error_label.get_visible() is True
    view.clear_error()
    assert view.error_label.get_visible() is False

    view.update_from_snapshot(
        LiveSnapshot(
            state="monitoring",
            connection_name="Phone hotspot",
            duration_seconds=3661,
            rx_bytes=1_500_000_000,
            tx_bytes=500_000_000,
            down_mbps=12.5,
            up_mbps=1.25,
        )
    )
    assert view.downloaded_value.get_text() == "1.500 GB"
    assert view.uploaded_value.get_text() == "0.500 GB"
    assert view.total_value.get_text() == "2.000 GB"
    assert view.download_speed_value.get_text() == "12.50 Mbps"
    assert view.upload_speed_value.get_text() == "1.25 Mbps"
    assert view.duration_value.get_text() == "01:01:01"
    assert view.empty_label.get_visible() is False


def test_dashboard_shows_disk_write_failure(gtk) -> None:
    from mobile_data_monitor.ui.dashboard_view import DashboardView

    view = DashboardView()
    view.update_from_snapshot(LiveSnapshot(state="monitoring", last_error="disk_write_failed"))
    assert view.error_label.get_visible() is True
    assert "Could not save session data" in view.error_label.get_text()
