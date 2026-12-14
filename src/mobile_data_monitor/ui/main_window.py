"""Main application window: header bar, start/stop controls, and dashboard."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from ..constants import APP_NAME, DEFAULT_WINDOW_HEIGHT, DEFAULT_WINDOW_WIDTH  # noqa: E402
from ..domain.models import Connection  # noqa: E402
from ..services.session_service import LiveSnapshot  # noqa: E402
from .dashboard_view import DashboardView  # noqa: E402


class MainWindow(Gtk.ApplicationWindow):
    """Single-window shell for the live-session MVP."""

    def __init__(
        self,
        application: Gtk.Application,
        dashboard: DashboardView,
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        on_close: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(application=application, title=APP_NAME)
        self.set_default_size(DEFAULT_WINDOW_WIDTH, DEFAULT_WINDOW_HEIGHT)
        self.dashboard = dashboard
        self.on_start = on_start
        self.on_stop = on_stop
        self.on_close = on_close
        self._has_connection = False
        self._running = False

        header = Gtk.HeaderBar()
        header.set_show_title_buttons(True)
        title = Gtk.Label(label=APP_NAME)
        title.add_css_class("title-large")
        header.set_title_widget(title)

        self.start_button = Gtk.Button(label="Start")
        self.start_button.add_css_class("suggested-action")
        self.start_button.connect("clicked", self._start_clicked)
        self.stop_button = Gtk.Button(label="Stop")
        self.stop_button.add_css_class("destructive-action")
        self.stop_button.connect("clicked", self._stop_clicked)
        header.pack_end(self.stop_button)
        header.pack_end(self.start_button)
        self.set_titlebar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        content.set_margin_top(24)
        content.set_margin_bottom(24)
        content.set_margin_start(24)
        content.set_margin_end(24)
        heading = Gtk.Label(label="Live data session")
        heading.set_xalign(0)
        heading.add_css_class("view-title")
        content.append(heading)
        content.append(dashboard)
        self.set_child(content)

        self.connect("close-request", self._close_requested)
        self._refresh_buttons()

    def set_connection(self, connection: Connection | None) -> None:
        """Update the designated connection and start-button availability."""
        self._has_connection = connection is not None
        self.dashboard.set_connection_name(
            connection.display_name if connection else None
        )
        self._refresh_buttons()

    def update(self, snapshot: LiveSnapshot) -> None:
        """Apply a live snapshot to the dashboard and button states."""
        self._running = snapshot.state in {"monitoring", "paused"}
        self.dashboard.update_from_snapshot(snapshot)
        self._refresh_buttons()

    def set_error(self, message: str | None) -> None:
        """Show an actionable shell-level error."""
        self.dashboard.set_error(message)

    def _refresh_buttons(self) -> None:
        self.start_button.set_sensitive(self._has_connection and not self._running)
        self.stop_button.set_sensitive(self._running)

    def _start_clicked(self, _button: Gtk.Button) -> None:
        self.on_start()

    def _stop_clicked(self, _button: Gtk.Button) -> None:
        self.on_stop()

    def _close_requested(self, _window: Gtk.Window) -> bool:
        if self.on_close is not None:
            return bool(self.on_close())
        return False


__all__ = ["MainWindow"]
