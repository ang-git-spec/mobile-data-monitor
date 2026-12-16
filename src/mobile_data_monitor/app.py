"""GTK application lifecycle, dark-theme loading, and the single 1 Hz timer."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")

from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from .constants import (  # noqa: E402
    APP_ID,
    APP_NAME,
    DEFAULT_DROP_DURATION_SECONDS,
    DEFAULT_DROP_THRESHOLD_PERCENT,
    SETTING_DROP_DURATION_SECONDS,
    SETTING_DROP_THRESHOLD_PERCENT,
)
from .services.alert_service import AlertService  # noqa: E402
from .services.clock import Clock, SystemClock  # noqa: E402
from .services.notification_service import NotificationService  # noqa: E402
from .services.recovery_service import RecoveryError, RecoveryService  # noqa: E402
from .services.network_manager import (  # noqa: E402
    ConnectionInfo,
    NetworkManagerAdapter,
)
from .services.repository import (  # noqa: E402
    ConnectionConfirmationRequired,
    Repository,
    initialize_database,
)
from .services.session_service import (  # noqa: E402
    SessionService,
    SessionServiceError,
)
from .services.traffic_source import TrafficSource  # noqa: E402
from .ui.alerts_view import AlertsView  # noqa: E402
from .ui.correlation_view import CorrelationView  # noqa: E402
from .ui.dashboard_view import DashboardView  # noqa: E402
from .ui.history_view import HistoryView  # noqa: E402
from .ui.main_window import MainWindow  # noqa: E402
from .ui.settings_dialog import SettingsDialog  # noqa: E402


class MobileDataMonitorApp(Gtk.Application):
    """Single-process GTK application for live hotspot measurement."""

    def __init__(
        self,
        repository: Repository | None = None,
        traffic_source: TrafficSource | None = None,
        clock: Clock | None = None,
        network_manager: NetworkManagerAdapter | None = None,
        confirm_close: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self._repository = repository
        self._owns_repository = repository is None
        self._clock = clock or SystemClock()
        self._traffic_source = traffic_source
        self._network_manager = network_manager
        self._confirm_close = confirm_close
        self._session_service: SessionService | None = None
        self._alert_service: AlertService | None = None
        self._notification_service: NotificationService | None = None
        self._recovery_service: RecoveryService | None = None
        self._window: Gtk.ApplicationWindow | None = None
        self._dashboard: DashboardView | None = None
        self._history: HistoryView | None = None
        self._alerts: AlertsView | None = None
        self._correlation: CorrelationView | None = None
        self._settings_dialog: SettingsDialog | None = None
        self._connection = None
        self._timer_id = 0

    # -- lifecycle -----------------------------------------------------

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.set_property("gtk-application-prefer-dark-theme", True)
        self._load_css()

    def do_activate(self) -> None:
        if self._window is not None:
            self._window.present()
            return
        try:
            self._ensure_services()
        except Exception as exc:  # pragma: no cover - requires a live display
            self._show_fatal_error(exc)
            return

        assert self._repository is not None
        dashboard = DashboardView(
            on_designate=self._on_designate,
            on_refresh=self._on_refresh_connections,
            on_settings=self._open_settings,
        )
        history = HistoryView(self._repository, self._session_service)
        history.on_changed = self._refresh_after_history_change
        alerts = AlertsView(
            self._repository, self._alert_service, on_changed=self._refresh_alerts
        )
        correlation = CorrelationView(
            self._repository,
            self._session_service,
            now_provider=self._clock.wall_time,
        )
        window = MainWindow(
            self,
            dashboard,
            on_start=self._on_start,
            on_stop=self._on_stop,
            on_close=self._on_close,
            history=history,
            on_focus=self._on_window_focus,
            alerts=alerts,
            correlation=correlation,
        )
        self._dashboard = dashboard
        self._history = history
        self._alerts = alerts
        self._correlation = correlation
        self._window = window

        try:
            self._connection = self._repository.get_designated_connection()
        except Exception as exc:  # pragma: no cover - database failure path
            window.set_error(f"Could not read the hotspot designation: {exc}")
            self._connection = None

        window.set_connection(self._connection)
        if self._connection is None:
            dashboard.set_empty_state(
                "No hotspot is designated yet. Choose and confirm the phone hotspot "
                "before starting a measurement."
            )
        self._refresh_connections()
        window.present()
        self._check_alerts_on_startup()
        self._check_recovery()

    def do_shutdown(self) -> None:
        self._stop_timer()
        self._stop_reconciliation()
        if (
            self._session_service is not None
            and self._session_service.is_active
        ):
            try:
                self._session_service.stop()
            except SessionServiceError:
                pass
        if self._owns_repository and self._repository is not None:
            self._repository.close()
            self._repository = None
        Gtk.Application.do_shutdown(self)

    # -- wiring --------------------------------------------------------

    def _ensure_services(self) -> None:
        if self._repository is None:
            self._repository = initialize_database()
            self._owns_repository = True
        if self._traffic_source is None:
            self._traffic_source = TrafficSource(clock=self._clock)
        if self._network_manager is None:
            self._network_manager = NetworkManagerAdapter(repository=self._repository)
            self._network_manager.watch(self._on_network_change)
        if self._notification_service is None:
            self._notification_service = NotificationService(application=self)
        if self._session_service is None:
            self._session_service = SessionService(
                self._repository,
                self._traffic_source,
                self._clock,
                notifier=self._notification_service,
                network_manager=self._network_manager,
            )
        assert self._session_service is not None
        self._session_service.add_drop_listener(self._on_drop_event)
        if self._alert_service is None:
            self._alert_service = AlertService(
                self._repository,
                notifier=self._notification_service,
                clock=self._clock,
                session_service=self._session_service,
            )
        if self._recovery_service is None:
            self._recovery_service = RecoveryService(
                self._repository,
                self._clock,
                self._session_service,
                notifier=self._notification_service,
            )

    # -- recovery ------------------------------------------------------

    def _check_recovery(self) -> None:
        """Offer Resume or Finalize when a previous run left a session open."""
        if self._recovery_service is None or self._window is None:
            return
        candidate = self._recovery_service.detect()
        if candidate is None:
            return
        if self._notification_service is not None:
            self._notification_service.recovery_prompt(candidate.session_id)
        self._window.present_recovery(
            candidate, self._on_recovery_resume, self._on_recovery_finalize
        )

    def _on_recovery_resume(self) -> None:
        if self._recovery_service is None or self._window is None:
            return
        try:
            snapshot = self._recovery_service.resume()
        except RecoveryError as exc:
            self._window.set_error(str(exc))
            return
        self._window.set_error(None)
        self._window.update(snapshot)
        if self._network_manager is not None:
            self._network_manager.start_reconciliation()
        if self._alert_service is not None:
            self._alert_service.reset_usage_cache()
        self._refresh_alerts()
        self._start_timer()

    def _on_recovery_finalize(self) -> None:
        if self._recovery_service is None or self._window is None:
            return
        try:
            self._recovery_service.finalize()
        except RecoveryError as exc:
            self._window.set_error(str(exc))
            return
        self._window.set_error(None)
        if self._history is not None:
            self._history.reload()
        if self._alert_service is not None:
            self._alert_service.reset_usage_cache()
        self._refresh_alerts()

    # -- alerts --------------------------------------------------------

    def _check_alerts_on_startup(self) -> None:
        """Show an in-app indicator for rules exceeded while the app was closed."""
        if self._alert_service is None or self._alerts is None:
            return
        exceeded = self._alert_service.check_exceeded_on_startup()
        self._alerts.set_exceeded(exceeded)

    def _refresh_alerts(self) -> None:
        if self._alerts is not None:
            self._alerts.refresh()

    def _on_drop_event(self, _event) -> None:
        """Refresh correlation and alerts when a suspected drop is recorded."""
        if self._correlation is not None:
            self._correlation.refresh()
        self._refresh_alerts()

    # -- settings ------------------------------------------------------

    def _open_settings(self) -> SettingsDialog | None:
        """Open detection, baseline, and usage-cycle controls."""
        if self._repository is None or self._window is None:
            return None
        percent = self._int_setting(
            SETTING_DROP_THRESHOLD_PERCENT, DEFAULT_DROP_THRESHOLD_PERCENT
        )
        duration = self._int_setting(
            SETTING_DROP_DURATION_SECONDS, DEFAULT_DROP_DURATION_SECONDS
        )
        cycle = self._repository.get_usage_cycle()
        dialog = SettingsDialog(
            self._window,
            threshold_percent=percent,
            duration_seconds=duration,
            start_day=cycle.start_day if cycle is not None else 1,
            on_save=self._save_detection_settings,
            on_recalibrate=self._recalibrate_baseline,
            on_reset_cycle=self._reset_cycle_usage,
        )
        self._settings_dialog = dialog
        dialog.present()
        return dialog

    def _int_setting(self, key: str, default: int) -> int:
        assert self._repository is not None
        value = self._repository.get_setting_value(key)
        try:
            return int(value) if value is not None else default
        except (TypeError, ValueError):
            return default

    def _save_detection_settings(
        self, threshold_percent: int, duration_seconds: int, start_day: int
    ) -> None:
        if self._repository is None:
            return
        now = self._clock.now_utc_iso()
        self._repository.set_setting(
            SETTING_DROP_THRESHOLD_PERCENT, str(threshold_percent), now
        )
        self._repository.set_setting(
            SETTING_DROP_DURATION_SECONDS, str(duration_seconds), now
        )
        if self._session_service is not None:
            self._session_service.configure_drop_detection(
                threshold_percent, duration_seconds
            )
            cycle = self._repository.get_usage_cycle()
            if cycle is None or cycle.start_day != start_day:
                self._session_service.set_cycle_start_day(start_day)
        if self._correlation is not None:
            self._correlation.refresh()

    def _recalibrate_baseline(self) -> None:
        if self._session_service is None:
            return
        try:
            self._session_service.recalibrate_baseline()
        except SessionServiceError as exc:
            if self._window is not None:
                self._window.set_error(str(exc))

    def _reset_cycle_usage(self) -> None:
        if self._session_service is None:
            return
        self._session_service.reset_cycle_usage()
        if self._correlation is not None:
            self._correlation.refresh()

    def _refresh_connections(self) -> None:
        if self._window is None:
            return
        self._window.set_connection(self._connection)
        if self._network_manager is None:
            return
        self._network_manager.refresh()
        connections = self._network_manager.list_connections()
        designated_id = self._connection.id if self._connection else None
        self._window.set_connections(connections, designated_id)
        if self._network_manager.last_error == "network_manager_permission_denied":
            self._window.set_error(
                "NetworkManager D-Bus access was denied. Monitoring cannot begin; "
                "no fallback to nmcli or root is attempted."
            )
        elif self._network_manager.last_error:
            self._window.set_error(
                "NetworkManager is not available. Start NetworkManager before "
                "monitoring; the application never selects a connection automatically."
            )
        else:
            self._window.set_error(None)
        self._refresh_route_warning(connections, designated_id)
        if self._session_service is not None and self._session_service.is_active:
            snapshot = self._session_service.on_network_change()
            self._window.update(snapshot)

    def _refresh_route_warning(self, connections, designated_id: int | None) -> None:
        if self._window is None:
            return
        default = next(
            (info for info in connections if info.is_default_route), None
        )
        self._window.set_default_route_warning(default, designated_id)

    def _on_network_change(self) -> None:
        self._refresh_connections()

    def _on_window_focus(self) -> None:
        """Refresh on focus; there is no idle timer or busy loop."""
        if self._network_manager is not None:
            self._refresh_connections()
        if self._history is not None and self._window is not None:
            self._history.reload()

    def _on_refresh_connections(self) -> None:
        self._refresh_connections()

    def _on_designate(self, info: ConnectionInfo) -> None:
        """Persist an explicit hotspot choice; never automatic."""
        if self._repository is None:
            return
        try:
            connection = self._repository.record_connection_observation(
                nm_uuid=info.nm_uuid,
                ssid=info.ssid,
                bssid=info.bssid,
                interface_name=info.interface_name,
                device_type=info.device_type,
                display_name=info.display_name,
                confirmed=True,
            )
        except ConnectionConfirmationRequired as exc:
            if self._window is not None:
                self._window.set_error(str(exc))
            return
        if self._session_service is not None and self._session_service.is_active:
            if (
                self._connection is not None
                and self._connection.identity_key == connection.identity_key
            ):
                self._apply_designation(connection)
                return
            snapshot = self._session_service.request_connection_change(connection)
            if self._window is not None:
                self._window.update(snapshot)
            self._confirm_mid_session_change(connection)
            return
        self._apply_designation(connection)

    def _confirm_mid_session_change(self, connection) -> None:
        if self._window is None:
            return
        dialog = Gtk.MessageDialog(
            transient_for=self._window,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text="Change the monitored connection?",
        )
        dialog.format_secondary_text(
            f"Counting is paused. Confirm that {connection.display_name} is the phone "
            "hotspot; the change is recorded in this session's details."
        )
        dialog.add_button("Keep paused", Gtk.ResponseType.CANCEL)
        dialog.add_button("Confirm change", Gtk.ResponseType.OK)
        dialog.connect("response", self._mid_session_change_response, connection)
        dialog.present()

    def _mid_session_change_response(self, dialog, response: int, connection) -> None:
        dialog.destroy()
        if response != Gtk.ResponseType.OK or self._session_service is None:
            return
        try:
            snapshot = self._session_service.confirm_connection_change(connection)
        except SessionServiceError as exc:
            if self._window is not None:
                self._window.set_error(str(exc))
            return
        self._apply_designation(connection)
        if self._window is not None:
            self._window.update(snapshot)

    def _apply_designation(self, connection) -> None:
        assert self._repository is not None
        self._repository.confirm_identity(connection.identity_key)
        self._repository.set_designated_connection(connection.id)
        self._connection = connection
        if self._window is not None:
            self._window.set_connection(connection)
            self._window.set_error(None)
            self._refresh_connections()

    def _refresh_after_history_change(self) -> None:
        if self._history is not None:
            self._history.reload()

    # -- session actions ----------------------------------------------

    def _on_start(self) -> None:
        if self._session_service is None or self._window is None:
            return
        if self._connection is None:
            self._window.set_error(
                "No hotspot is designated. Explicitly choose the phone hotspot first; "
                "the application never selects a connection automatically."
            )
            return
        try:
            snapshot = self._session_service.start(self._connection)
        except (SessionServiceError, ConnectionConfirmationRequired) as exc:
            self._window.set_error(str(exc))
            return
        self._window.set_error(None)
        self._window.update(snapshot)
        if self._network_manager is not None:
            self._network_manager.start_reconciliation()
        self._start_timer()

    def _on_stop(self) -> None:
        if self._session_service is None or self._window is None:
            return
        try:
            snapshot = self._session_service.stop()
        except SessionServiceError as exc:
            self._window.set_error(str(exc))
            return
        self._window.update(snapshot)
        self._stop_timer()
        self._stop_reconciliation()
        if self._history is not None:
            self._history.reload()
        if self._alert_service is not None:
            self._alert_service.reset_usage_cache()
            self._alert_service.evaluate(force=True)
        self._refresh_alerts()

    def _on_tick(self) -> bool:
        if self._session_service is None or self._window is None:
            self._timer_id = 0
            return GLib.SOURCE_REMOVE
        try:
            snapshot = self._session_service.tick()
        except Exception as exc:  # pragma: no cover - defensive UI boundary
            self._window.set_error(f"Monitoring stopped after an unexpected error: {exc}")
            self._stop_timer()
            return GLib.SOURCE_REMOVE
        self._window.update(snapshot)
        if self._alert_service is not None:
            self._alert_service.observe_snapshot(snapshot)
            fired = self._alert_service.evaluate()
            if fired:
                self._refresh_alerts()
        if not self._session_service.is_active:
            self._timer_id = 0
            self._stop_reconciliation()
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _on_close(self) -> bool:
        active = self._session_service is not None and self._session_service.is_active
        if not active:
            self._stop_timer()
            self._stop_reconciliation()
            return False
        if self._confirm_close is not None:
            if not self._confirm_close():
                return True
            self._stop_for_exit()
            return False
        self._show_close_warning()
        return True

    def _show_close_warning(self) -> None:
        if self._window is None:
            return
        dialog = Gtk.MessageDialog(
            transient_for=self._window,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.NONE,
            text="Monitoring will stop",
        )
        dialog.format_secondary_text(
            "Closing the app stops the active measurement. The session is saved "
            "before exit, so no completed totals are lost."
        )
        dialog.add_button("Keep monitoring", Gtk.ResponseType.CANCEL)
        dialog.add_button("Stop and close", Gtk.ResponseType.OK)
        dialog.connect("response", self._close_warning_response)
        dialog.present()

    def _close_warning_response(self, dialog, response: int) -> None:
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return
        self._stop_for_exit()
        if self._window is not None:
            self._window.close()

    def _stop_for_exit(self) -> None:
        if self._session_service is not None and self._session_service.is_active:
            try:
                self._session_service.stop()
            except SessionServiceError:
                pass
        self._stop_timer()
        self._stop_reconciliation()

    def _start_timer(self) -> None:
        self._stop_timer()
        self._timer_id = GLib.timeout_add(1000, self._on_tick)

    def _stop_timer(self) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0

    def _stop_reconciliation(self) -> None:
        if self._network_manager is not None:
            self._network_manager.stop_reconciliation()

    # -- presentation --------------------------------------------------

    def _load_css(self) -> None:
        css_path = Path(__file__).with_name("ui") / "style.css"
        provider = Gtk.CssProvider()
        try:
            provider.load_from_data(css_path.read_bytes())
        except (OSError, GLib.Error):  # pragma: no cover - packaging failure path
            return
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def _show_fatal_error(self, error: Exception) -> None:
        window = Gtk.ApplicationWindow(application=self, title=APP_NAME)
        window.set_default_size(560, 220)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(24)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)
        heading = Gtk.Label(label="Mobile Data Monitor could not start")
        heading.set_xalign(0)
        heading.add_css_class("view-title")
        detail = Gtk.Label(label=str(error))
        detail.set_xalign(0)
        detail.set_wrap(True)
        detail.add_css_class("error-label")
        box.append(heading)
        box.append(detail)
        window.set_child(box)
        window.present()
        self._window = window


__all__ = ["MobileDataMonitorApp"]
