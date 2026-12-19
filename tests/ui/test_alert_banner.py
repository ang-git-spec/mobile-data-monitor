"""Fired-alert banner visibility across pages and dismiss behavior."""

from __future__ import annotations

import pytest

from fakes import FakeClock

from mobile_data_monitor.services.alert_service import AlertService

pytestmark = pytest.mark.xvfb
GB = 1_000_000_000


def _window(gtk_application):
    from mobile_data_monitor.ui.dashboard_view import DashboardView
    from mobile_data_monitor.ui.main_window import MainWindow

    return MainWindow(
        gtk_application,
        DashboardView(),
        on_start=lambda: None,
        on_stop=lambda: None,
    )


def test_banner_is_visible_on_every_page_and_dismissible(gtk, gtk_application) -> None:
    window = _window(gtk_application)
    try:
        assert window.alert_banner.get_visible() is False
        window.show_alert_banner(
            "Rule #1 · Both / Total · 1.5 GB used vs 1.0 GB threshold · Day (day:2026-12-14)"
        )
        assert window.alert_banner.get_visible() is True
        assert "Rule #1" in window.alert_banner_label.get_text()

        window.show_alert_banner(["first", "second"])
        assert window.alert_banner_label.get_text() == "first\nsecond"

        window.dismiss_alert_button.emit("clicked")
        assert window.alert_banner.get_visible() is False
        assert window.alert_banner_label.get_text() == ""

        window.show_alert_banner(["again"])
        window.clear_alert_banner()
        assert window.alert_banner.get_visible() is False
    finally:
        window.destroy()


def test_fired_alert_message_includes_rule_metric_usage_and_period(
    gtk, gtk_application, repository
) -> None:
    from mobile_data_monitor.app import MobileDataMonitorApp

    app = MobileDataMonitorApp(repository=repository)
    window = _window(gtk_application)
    app._window = window
    try:
        clock = FakeClock()
        service = AlertService(repository, clock=clock)
        rule = service.create_rule(1 * GB, "day", metric="download")
        service.add_usage(1_500_000_000)
        events = service.evaluate()
        assert len(events) == 1

        app._show_fired_alerts(events)
        text = window.alert_banner_label.get_text()
        assert window.alert_banner.get_visible() is True
        assert f"Rule #{rule.id}" in text
        assert "Download" in text
        assert "1.5 GB used vs 1.0 GB threshold" in text
        assert "Day (day:2026-12-14)" in text
    finally:
        window.destroy()
