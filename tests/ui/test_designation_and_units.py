"""Hotspot designation persistence and display-unit persistence through the app."""

from __future__ import annotations

import pytest

from fakes import make_connection

from mobile_data_monitor.constants import (
    SETTING_SPEED_UNIT,
    SETTING_VOLUME_UNIT,
)

pytestmark = pytest.mark.xvfb


def _window(gtk_application):
    from mobile_data_monitor.ui.dashboard_view import DashboardView
    from mobile_data_monitor.ui.main_window import MainWindow

    dashboard = DashboardView()
    window = MainWindow(
        gtk_application,
        dashboard,
        on_start=lambda: None,
        on_stop=lambda: None,
    )
    return window, dashboard


def test_designation_persists_and_is_shown_after_restart(
    gtk, gtk_application, repository
) -> None:
    from mobile_data_monitor.app import MobileDataMonitorApp

    app = MobileDataMonitorApp(repository=repository)
    window, dashboard = _window(gtk_application)
    app._window = window
    try:
        connection = repository.insert_connection(make_connection(id=None))
        app._apply_designation(connection)

        assert repository.get_designated_connection().id == connection.id
        assert "Monitored connection: Phone hotspot" in (
            dashboard.connection_label.get_text()
        )

        # A new app instance over the same database reads the same designation.
        restarted = MobileDataMonitorApp(repository=repository)
        designated = repository.get_designated_connection()
        assert designated.id == connection.id
        assert restarted._connection is None  # loaded during do_activate
    finally:
        window.destroy()


def test_display_units_persist_and_apply_to_the_dashboard(
    gtk, gtk_application, repository
) -> None:
    from mobile_data_monitor.app import MobileDataMonitorApp
    from mobile_data_monitor.services.session_service import LiveSnapshot

    app = MobileDataMonitorApp(repository=repository)
    window, dashboard = _window(gtk_application)
    app._window = window
    app._dashboard = dashboard
    try:
        assert app._display_units() == ("GB", "Mbps")

        dashboard.update_from_snapshot(
            LiveSnapshot(state="monitoring", rx_bytes=1_500_000_000)
        )
        app._save_detection_settings(50, 120, 1, False, "MB", "Kbps")
        assert repository.get_setting_value(SETTING_VOLUME_UNIT) == "MB"
        assert repository.get_setting_value(SETTING_SPEED_UNIT) == "Kbps"
        assert dashboard.downloaded_value.get_text() == "1500.000 MB"
        assert app._display_units() == ("MB", "Kbps")

        # Invalid persisted values fall back to the defaults per key.
        repository.set_setting(SETTING_VOLUME_UNIT, "TB", "2026-12-14T16:00:00Z")
        assert app._display_units() == ("GB", "Kbps")
    finally:
        window.destroy()
