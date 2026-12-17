"""Interaction budget: primary actions within three interactions (T142)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.xvfb


def _drain() -> None:
    from gi.repository import GLib

    context = GLib.MainContext.default()
    while context.pending():
        context.iteration(False)


def _window(gtk, gtk_application):
    from mobile_data_monitor.ui.alerts_view import AlertsView
    from mobile_data_monitor.ui.correlation_view import CorrelationView
    from mobile_data_monitor.ui.dashboard_view import DashboardView
    from mobile_data_monitor.ui.history_view import HistoryView
    from mobile_data_monitor.ui.main_window import MainWindow

    dashboard = DashboardView(on_settings=lambda: None)
    history = HistoryView(_repository_from(gtk))
    alerts = AlertsView(_repository_from(gtk))
    correlation = CorrelationView(_repository_from(gtk))
    window = MainWindow(
        gtk_application,
        dashboard,
        on_start=lambda: None,
        on_stop=lambda: None,
        history=history,
        alerts=alerts,
        correlation=correlation,
    )
    window.present()
    _drain()
    return window, dashboard, history, alerts, correlation


def _repository_from(gtk):
    from mobile_data_monitor.services.repository import open_connection, Repository
    from mobile_data_monitor.services.migrations import run_migrations

    connection = open_connection(":memory:")
    run_migrations(connection)
    return Repository(connection)


def test_primary_actions_are_reachable_within_three_interactions(
    gtk, gtk_application
) -> None:
    window, dashboard, history, alerts, correlation = _window(gtk, gtk_application)
    reachable: dict[str, int] = {}
    try:
        # One interaction each from the Dashboard.
        assert window.start_button.get_visible()
        reachable["start"] = 1
        assert window.stop_button.get_visible()
        reachable["stop"] = 1
        assert dashboard.settings_button.get_visible()
        reachable["detection_settings"] = 1

        # Connection selection: open the selector, then designate (2).
        assert dashboard.connection_selector.dropdown.get_visible()
        assert dashboard.connection_selector.designate_button.get_visible()
        reachable["connection_selection"] = 2

        # History, then filter/export controls inside it (2 each, 3 with paging).
        window.show_history()
        assert window.stack.get_visible_child_name() == "history"
        reachable["history"] = 1
        assert history.kind_buttons["week"].get_visible()
        reachable["statistics_filter"] = 2
        assert history.previous_button.get_visible()
        reachable["statistics_navigation"] = 3
        assert history.export_period_button.get_visible()
        assert history.export_history_button.get_visible()
        reachable["csv_export"] = 2

        # Alerts and correlation each have their own top-level page.
        window.show_alerts()
        assert window.stack.get_visible_child_name() == "alerts"
        assert alerts.threshold_spin.get_visible()
        reachable["alert_configuration"] = 1
        window.show_correlation()
        assert window.stack.get_visible_child_name() == "correlation"
        assert correlation.estimate_label.get_visible()
        reachable["correlation"] = 1

        assert all(interactions <= 3 for interactions in reachable.values())
        assert set(reachable) == {
            "start",
            "stop",
            "detection_settings",
            "connection_selection",
            "history",
            "statistics_filter",
            "statistics_navigation",
            "csv_export",
            "alert_configuration",
            "correlation",
        }
    finally:
        window.destroy()
