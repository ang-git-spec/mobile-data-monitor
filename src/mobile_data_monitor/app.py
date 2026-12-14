"""GTK application lifecycle, dark-theme loading, and the single 1 Hz timer."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")

from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from .constants import APP_ID, APP_NAME  # noqa: E402
from .services.clock import Clock, SystemClock  # noqa: E402
from .services.repository import Repository, initialize_database  # noqa: E402
from .services.session_service import (  # noqa: E402
    SessionService,
    SessionServiceError,
)
from .services.traffic_source import TrafficSource  # noqa: E402
from .ui.dashboard_view import DashboardView  # noqa: E402
from .ui.main_window import MainWindow  # noqa: E402


class MobileDataMonitorApp(Gtk.Application):
    """Single-process GTK application for live hotspot measurement."""

    def __init__(
        self,
        repository: Repository | None = None,
        traffic_source: TrafficSource | None = None,
        clock: Clock | None = None,
    ) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self._repository = repository
        self._owns_repository = repository is None
        self._clock = clock or SystemClock()
        self._traffic_source = traffic_source
        self._session_service: SessionService | None = None
        self._window: Gtk.ApplicationWindow | None = None
        self._dashboard: DashboardView | None = None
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
        dashboard = DashboardView()
        window = MainWindow(
            self,
            dashboard,
            on_start=self._on_start,
            on_stop=self._on_stop,
            on_close=self._on_close,
        )
        self._dashboard = dashboard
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
        window.present()

    def do_shutdown(self) -> None:
        self._stop_timer()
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
        if self._session_service is None:
            self._session_service = SessionService(
                self._repository, self._traffic_source, self._clock
            )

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
        except SessionServiceError as exc:
            self._window.set_error(str(exc))
            return
        self._window.set_error(None)
        self._window.update(snapshot)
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
        if not self._session_service.is_active:
            self._timer_id = 0
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _on_close(self) -> bool:
        if self._session_service is not None and self._session_service.is_active:
            try:
                self._session_service.stop()
            except SessionServiceError:
                pass
        self._stop_timer()
        return False

    def _start_timer(self) -> None:
        self._stop_timer()
        self._timer_id = GLib.timeout_add(1000, self._on_tick)

    def _stop_timer(self) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0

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
