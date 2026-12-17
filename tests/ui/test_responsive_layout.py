"""Responsive layout at the 1024x600 minimum and at a larger size (T143)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.xvfb


def _drain() -> None:
    from gi.repository import GLib

    context = GLib.MainContext.default()
    while context.pending():
        context.iteration(False)


def _build(gtk, gtk_application, width: int, height: int):
    from mobile_data_monitor.services.migrations import run_migrations
    from mobile_data_monitor.services.repository import Repository, open_connection
    from mobile_data_monitor.ui.alerts_view import AlertsView
    from mobile_data_monitor.ui.correlation_view import CorrelationView
    from mobile_data_monitor.ui.dashboard_view import DashboardView
    from mobile_data_monitor.ui.history_view import HistoryView
    from mobile_data_monitor.ui.main_window import MainWindow

    connection = open_connection(":memory:")
    run_migrations(connection)
    repository = Repository(connection)
    window = MainWindow(
        gtk_application,
        DashboardView(),
        on_start=lambda: None,
        on_stop=lambda: None,
        history=HistoryView(repository),
        alerts=AlertsView(repository),
        correlation=CorrelationView(repository),
    )
    window.set_default_size(width, height)
    window.present()
    _drain()
    return window, repository


def test_minimum_window_size_fits_without_clipping(gtk, gtk_application) -> None:
    from gi.repository import Gtk

    window, repository = _build(gtk, gtk_application, 1024, 600)
    try:
        content = window.get_child()
        min_width, _natural_width, _b1, _b2 = content.measure(
            Gtk.Orientation.HORIZONTAL, -1
        )
        min_height, _natural_height, _b3, _b4 = content.measure(
            Gtk.Orientation.VERTICAL, min_width
        )
        assert min_width <= 1024, f"content requires {min_width}px width"
        assert min_height <= 600, f"content requires {min_height}px height"

        # Every primary page is usable at this size.
        for name in ("dashboard", "history", "alerts", "correlation"):
            window.stack.set_visible_child_name(name)
            _drain()
            child = window.stack.get_visible_child()
            assert child.get_width() <= window.get_width()
            assert child.get_visible()
    finally:
        window.destroy()
        repository.close()


def test_larger_resize_restores_more_space(gtk, gtk_application) -> None:
    small, small_repo = _build(gtk, gtk_application, 1024, 600)
    large, large_repo = _build(gtk, gtk_application, 1600, 1000)
    try:
        assert large.get_width() >= small.get_width()
        assert large.get_width() >= 1200
        # The content area reflows into the extra space rather than staying fixed.
        assert large.stack.get_width() > small.stack.get_width()
        assert large.stack.get_height() > small.stack.get_height()
    finally:
        small.destroy()
        large.destroy()
        small_repo.close()
        large_repo.close()
