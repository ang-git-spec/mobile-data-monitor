"""Main application window: header bar, navigation, start/stop controls, and views."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from ..constants import APP_NAME, DEFAULT_WINDOW_HEIGHT, DEFAULT_WINDOW_WIDTH  # noqa: E402
from ..domain.models import Connection  # noqa: E402
from ..services.session_service import LiveSnapshot  # noqa: E402
from .alerts_view import AlertsView  # noqa: E402
from .correlation_view import CorrelationView  # noqa: E402
from .dashboard_view import DashboardView  # noqa: E402
from .history_view import HistoryView  # noqa: E402
from .recovery_dialog import RecoveryDialog  # noqa: E402


class MainWindow(Gtk.ApplicationWindow):
    """Single-window shell with Dashboard and History navigation."""

    def __init__(
        self,
        application: Gtk.Application,
        dashboard: DashboardView,
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        on_close: Callable[[], bool] | None = None,
        history: HistoryView | None = None,
        on_focus: Callable[[], None] | None = None,
        alerts: AlertsView | None = None,
        correlation: CorrelationView | None = None,
    ) -> None:
        super().__init__(application=application, title=APP_NAME)
        self.set_default_size(DEFAULT_WINDOW_WIDTH, DEFAULT_WINDOW_HEIGHT)
        self.dashboard = dashboard
        self.history = history
        self.alerts = alerts
        self.correlation = correlation
        self.recovery_dialog: RecoveryDialog | None = None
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

        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        nav.add_css_class("linked")
        self.dashboard_toggle = Gtk.ToggleButton(label="Dashboard")
        self.dashboard_toggle.set_active(True)
        self.dashboard_toggle.connect("clicked", lambda _button: self.show_dashboard())
        nav.append(self.dashboard_toggle)
        self.history_toggle = Gtk.ToggleButton(label="History")
        self.history_toggle.set_group(self.dashboard_toggle)
        self.history_toggle.connect("clicked", lambda _button: self.show_history())
        self.history_toggle.set_sensitive(history is not None)
        nav.append(self.history_toggle)
        self.alerts_toggle = Gtk.ToggleButton(label="Alerts")
        self.alerts_toggle.set_group(self.dashboard_toggle)
        self.alerts_toggle.connect("clicked", lambda _button: self.show_alerts())
        self.alerts_toggle.set_sensitive(alerts is not None)
        nav.append(self.alerts_toggle)
        self.correlation_toggle = Gtk.ToggleButton(label="Correlation")
        self.correlation_toggle.set_group(self.dashboard_toggle)
        self.correlation_toggle.connect(
            "clicked", lambda _button: self.show_correlation()
        )
        self.correlation_toggle.set_sensitive(correlation is not None)
        nav.append(self.correlation_toggle)
        header.pack_start(nav)

        self.start_button = Gtk.Button(label="Start")
        self.start_button.add_css_class("suggested-action")
        self.start_button.connect("clicked", self._start_clicked)
        self.stop_button = Gtk.Button(label="Stop")
        self.stop_button.add_css_class("destructive-action")
        self.stop_button.connect("clicked", self._stop_clicked)
        header.pack_end(self.stop_button)
        header.pack_end(self.start_button)
        self.set_titlebar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        content.set_margin_top(18)
        content.set_margin_bottom(18)
        content.set_margin_start(18)
        content.set_margin_end(18)
        heading = Gtk.Label(label="Live data session")
        heading.set_xalign(0)
        heading.add_css_class("view-title")
        content.append(heading)

        # Alert banner sits above the stack so a fired rule is visible from every
        # page (Dashboard, History, Alerts, Correlation) until dismissed.
        self.alert_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.alert_banner.add_css_class("alert-banner")
        self.alert_banner_label = Gtk.Label(label="")
        self.alert_banner_label.set_xalign(0)
        self.alert_banner_label.set_wrap(True)
        self.alert_banner_label.set_hexpand(True)
        self.alert_banner.append(self.alert_banner_label)
        self.dismiss_alert_button = Gtk.Button(label="Dismiss")
        self.dismiss_alert_button.connect(
            "clicked", lambda _button: self.clear_alert_banner()
        )
        self.alert_banner.append(self.dismiss_alert_button)
        self.alert_banner.set_visible(False)
        content.append(self.alert_banner)

        self.stack = Gtk.Stack()
        self.stack.set_vexpand(True)
        self.stack.add_named(dashboard, "dashboard")
        if history is not None:
            self.stack.add_named(history, "history")
        if alerts is not None:
            self.stack.add_named(alerts, "alerts")
        if correlation is not None:
            self.stack.add_named(correlation, "correlation")
        self.stack.set_visible_child_name("dashboard")
        # The stack's minimum is the tallest page. Scrolling the whole stack keeps
        # every page usable at the 1024x600 minimum without nested busy loops.
        self.stack_scroller = Gtk.ScrolledWindow()
        self.stack_scroller.set_policy(
            Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC
        )
        self.stack_scroller.set_vexpand(True)
        self.stack_scroller.set_child(self.stack)
        content.append(self.stack_scroller)
        self.set_child(content)

        self.connect("close-request", self._close_requested)
        if on_focus is not None:
            focus = Gtk.EventControllerFocus()
            focus.connect("enter", lambda _controller: on_focus())
            self.add_controller(focus)
        self._refresh_buttons()

    def set_connection(self, connection: Connection | None) -> None:
        """Update the designated connection and start-button availability."""
        self._has_connection = connection is not None
        self.dashboard.set_connection_name(
            connection.display_name if connection else None
        )
        self._refresh_buttons()

    def set_connections(self, connections, designated_id: int | None = None) -> None:
        """Update the explicit connection selector."""
        self.dashboard.set_connections(connections, designated_id)

    def set_default_route_warning(
        self, connection, designated_id: int | None = None
    ) -> None:
        """Relay the default-route warning to the dashboard."""
        self.dashboard.set_default_route_warning(connection, designated_id)

    def show_dashboard(self) -> None:
        """Switch to the live dashboard."""
        self.dashboard_toggle.set_active(True)
        self.stack.set_visible_child_name("dashboard")

    def show_history(self) -> None:
        """Switch to session history and refresh its current page."""
        if self.history is None:
            return
        self.history_toggle.set_active(True)
        self.stack.set_visible_child_name("history")
        self.history.reload()

    def show_alerts(self) -> None:
        """Switch to alert configuration and refresh rules and events."""
        if self.alerts is None:
            return
        self.alerts_toggle.set_active(True)
        self.stack.set_visible_child_name("alerts")
        self.alerts.refresh()

    def show_correlation(self) -> None:
        """Switch to FUP correlation and refresh its cycle and events."""
        if self.correlation is None:
            return
        self.correlation_toggle.set_active(True)
        self.stack.set_visible_child_name("correlation")
        self.correlation.refresh()

    def present_recovery(self, candidate, on_resume, on_finalize) -> RecoveryDialog:
        """Open the Resume-or-Finalize prompt for an interrupted session."""
        dialog = RecoveryDialog(self, candidate, on_resume, on_finalize)
        self.recovery_dialog = dialog
        dialog.present()
        return dialog

    def update(self, snapshot: LiveSnapshot) -> None:
        """Apply a live snapshot to the dashboard and button states."""
        self._running = snapshot.state in {"monitoring", "paused"}
        self.dashboard.update_from_snapshot(snapshot)
        self._refresh_buttons()

    def show_alert_banner(self, messages) -> None:
        """Show one or more fired-alert messages prominently on every page."""
        items = [messages] if isinstance(messages, str) else list(messages)
        if not items:
            self.clear_alert_banner()
            return
        self.alert_banner_label.set_text("\n".join(items))
        self.alert_banner.set_visible(True)

    def clear_alert_banner(self) -> None:
        """Hide and empty the fired-alert banner."""
        self.alert_banner.set_visible(False)
        self.alert_banner_label.set_text("")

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
