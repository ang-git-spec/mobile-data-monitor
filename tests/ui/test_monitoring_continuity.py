"""Monitoring and live updates continue while the window is minimized (T152)."""

from __future__ import annotations

import pytest

from fakes import FakeClock, FakeTrafficSource, make_connection

from mobile_data_monitor.services.session_service import SessionService

pytestmark = pytest.mark.xvfb


def _drain() -> None:
    from gi.repository import GLib

    context = GLib.MainContext.default()
    while context.pending():
        context.iteration(False)


def test_live_updates_continue_while_the_window_is_minimized(
    gtk, gtk_application, repository
) -> None:
    from mobile_data_monitor.ui.dashboard_view import DashboardView
    from mobile_data_monitor.ui.main_window import MainWindow

    clock = FakeClock()
    connection = repository.insert_connection(make_connection(id=None))
    service = SessionService(
        repository,
        FakeTrafficSource(
            clock=clock,
            counters_by_interface={"wlan0": (0, 0)},
            steps_by_interface={"wlan0": (250_000, 125_000)},
        ),
        clock,
    )
    dashboard = DashboardView()
    window = MainWindow(
        gtk_application,
        dashboard,
        on_start=lambda: None,
        on_stop=lambda: None,
    )
    window.set_connection(connection)
    window.present()
    _drain()
    try:
        service.start(connection)
        window.update(service.get_snapshot())
        window.minimize()
        _drain()

        for _ in range(5):
            clock.advance(1)
            window.update(service.tick())

        snapshot = service.get_snapshot()
        assert snapshot.rx_bytes == 5 * 250_000
        assert snapshot.duration_seconds == 5
        assert dashboard.downloaded_value.get_text() == "0.001 GB"
        assert dashboard.duration_value.get_text() == "00:00:05"
        assert service.is_active is True
    finally:
        service.stop()
        window.destroy()
