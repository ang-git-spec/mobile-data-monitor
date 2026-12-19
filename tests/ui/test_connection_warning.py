"""Starting without a designated hotspot warns and never auto-counts (T152)."""

from __future__ import annotations

import pytest

from fakes import FakeClock, FakeTrafficSource

from mobile_data_monitor.services.session_service import SessionService

pytestmark = pytest.mark.xvfb


def test_start_without_designation_warns_and_creates_no_session(
    gtk, gtk_application, repository
) -> None:
    from mobile_data_monitor.app import MobileDataMonitorApp
    from mobile_data_monitor.ui.dashboard_view import DashboardView
    from mobile_data_monitor.ui.main_window import MainWindow

    clock = FakeClock()
    source = FakeTrafficSource(clock=clock)
    app = MobileDataMonitorApp(
        repository=repository, traffic_source=source, clock=clock
    )
    dashboard = DashboardView()
    window = MainWindow(
        gtk_application,
        dashboard,
        on_start=lambda: None,
        on_stop=lambda: None,
    )
    window.set_connection(None)
    try:
        # With no designation the Start control is unavailable and the dashboard
        # states the explicit-choice requirement; no connection is auto-selected.
        assert window.start_button.get_sensitive() is False
        assert dashboard.empty_label.get_visible() is True
        assert "No hotspot is designated yet" in dashboard.empty_label.get_text()

        app._window = window
        app._session_service = SessionService(repository, source, clock)
        app._connection = None
        app._network_manager = None
        app._on_start()

        assert dashboard.error_label.get_visible() is True
        assert "No hotspot is designated" in dashboard.error_label.get_text()
        assert "non-hotspot traffic may be counted" in dashboard.error_label.get_text()
        assert app._session_service.is_active is False
        assert repository.count_sessions() == 0
        assert repository.get_open_session() is None
    finally:
        window.destroy()
