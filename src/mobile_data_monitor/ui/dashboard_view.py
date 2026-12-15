"""Dashboard view for live totals, speeds, duration, and session state."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from ..domain.units import format_duration, format_gb, format_mbps  # noqa: E402
from ..services.network_manager import ConnectionInfo  # noqa: E402
from ..services.session_service import LiveSnapshot  # noqa: E402
from .widgets import ConnectionSelector  # noqa: E402

_STATE_LABELS = {
    "idle": "Idle",
    "monitoring": "Monitoring",
    "paused": "Paused — hotspot unavailable",
    "stopped": "Stopped",
}


class DashboardView(Gtk.Box):
    """Live session readout with explicit empty, warning, and error states."""

    def __init__(
        self,
        on_designate=None,
        on_refresh=None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.add_css_class("dashboard")

        self.connection_label = Gtk.Label(label="No hotspot designated")
        self.connection_label.set_xalign(0)
        self.connection_label.add_css_class("connection-label")
        self.append(self.connection_label)

        self.state_label = Gtk.Label(label=_STATE_LABELS["idle"])
        self.state_label.set_xalign(0)
        self.state_label.add_css_class("state-label")
        self.append(self.state_label)

        self.empty_label = Gtk.Label(label="")
        self.empty_label.set_xalign(0)
        self.empty_label.set_wrap(True)
        self.empty_label.add_css_class("empty-label")
        self.empty_label.set_visible(False)
        self.append(self.empty_label)

        self.error_label = Gtk.Label(label="")
        self.error_label.set_xalign(0)
        self.error_label.set_wrap(True)
        self.error_label.add_css_class("error-label")
        self.error_label.set_visible(False)
        self.append(self.error_label)

        self.connection_selector = ConnectionSelector(
            on_designate=on_designate, on_refresh=on_refresh
        )
        self.append(self.connection_selector)

        self.route_warning_label = Gtk.Label(label="")
        self.route_warning_label.set_xalign(0)
        self.route_warning_label.set_wrap(True)
        self.route_warning_label.add_css_class("warning-label")
        self.route_warning_label.set_visible(False)
        self.append(self.route_warning_label)

        self.excluded_label = Gtk.Label(label="")
        self.excluded_label.set_xalign(0)
        self.excluded_label.set_wrap(True)
        self.excluded_label.add_css_class("empty-label")
        self.excluded_label.set_visible(False)
        self.append(self.excluded_label)

        grid = Gtk.Grid(column_spacing=18, row_spacing=18)
        grid.set_halign(Gtk.Align.START)
        self.append(grid)

        self.downloaded_value = self._metric(grid, "Downloaded", 0, 0)
        self.uploaded_value = self._metric(grid, "Uploaded", 1, 0)
        self.total_value = self._metric(grid, "Total usage", 2, 0)
        self.download_speed_value = self._metric(grid, "Download speed", 0, 1)
        self.upload_speed_value = self._metric(grid, "Upload speed", 1, 1)
        self.duration_value = self._metric(grid, "Session duration", 2, 1)

        self.downloaded_value.set_text(format_gb(0))
        self.uploaded_value.set_text(format_gb(0))
        self.total_value.set_text(format_gb(0))
        self.download_speed_value.set_text(format_mbps(0))
        self.upload_speed_value.set_text(format_mbps(0))
        self.duration_value.set_text(format_duration(0))

    @staticmethod
    def _metric(grid: Gtk.Grid, title: str, column: int, row: int) -> Gtk.Label:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.add_css_class("metric-card")
        card.set_size_request(190, -1)
        heading = Gtk.Label(label=title)
        heading.set_xalign(0)
        heading.add_css_class("metric-title")
        value = Gtk.Label(label="—")
        value.set_xalign(0)
        value.add_css_class("metric-value")
        card.append(heading)
        card.append(value)
        grid.attach(card, column, row, 1, 1)
        return value

    def set_connection_name(self, name: str | None) -> None:
        """Show the designated connection or an explicit no-connection state."""
        if name:
            self.connection_label.set_text(f"Monitored connection: {name}")
            self.empty_label.set_visible(False)
        else:
            self.connection_label.set_text("No hotspot designated")
            self.set_empty_state(
                "No hotspot is designated yet. Choose and confirm the phone hotspot "
                "before starting a measurement."
            )

    def set_connections(
        self,
        connections,
        designated_id: int | None = None,
    ) -> None:
        """Show discovered connections without auto-selecting a hotspot."""
        self.connection_selector.set_connections(connections, designated_id)
        excluded = [
            info.display_name for info in connections if info.is_excluded
        ]
        if excluded:
            self.excluded_label.set_text(
                "Excluded from hotspot candidacy: " + ", ".join(excluded)
            )
            self.excluded_label.set_visible(True)
        else:
            self.excluded_label.set_visible(False)

    def set_default_route_warning(
        self, connection: ConnectionInfo | None, designated_id: int | None = None
    ) -> None:
        """Warn when the default route is not the explicitly designated hotspot."""
        if connection is None:
            self.route_warning_label.set_visible(False)
            return
        if connection.connection_id is not None and connection.connection_id == designated_id:
            self.route_warning_label.set_visible(False)
            return
        self.route_warning_label.set_text(
            f"Warning: the system default route is {connection.display_name}, "
            "not the designated hotspot. Only the designated interface is counted; "
            "other traffic is ignored."
        )
        self.route_warning_label.set_visible(True)

    def set_selector_error(self, message: str | None) -> None:
        """Relay a NetworkManager availability or permission warning."""
        self.connection_selector.set_error(message)

    def set_empty_state(self, message: str | None) -> None:
        """Show or clear the non-error empty-state message."""
        if message:
            self.empty_label.set_text(message)
            self.empty_label.set_visible(True)
        else:
            self.empty_label.set_visible(False)

    def set_error(self, message: str | None) -> None:
        """Show or clear an actionable error message."""
        if message:
            self.error_label.set_text(message)
            self.error_label.set_visible(True)
        else:
            self.clear_error()

    def clear_error(self) -> None:
        """Hide the dashboard error label."""
        self.error_label.set_visible(False)

    def update_from_snapshot(self, snapshot: LiveSnapshot) -> None:
        """Render one immutable live snapshot."""
        self.state_label.set_text(_STATE_LABELS.get(snapshot.state, snapshot.state.title()))
        self.downloaded_value.set_text(format_gb(snapshot.rx_bytes))
        self.uploaded_value.set_text(format_gb(snapshot.tx_bytes))
        self.total_value.set_text(format_gb(snapshot.total_bytes))
        self.download_speed_value.set_text(format_mbps(snapshot.down_mbps))
        self.upload_speed_value.set_text(format_mbps(snapshot.up_mbps))
        self.duration_value.set_text(format_duration(snapshot.duration_seconds))

        if snapshot.connection_name:
            self.connection_label.set_text(
                f"Monitored connection: {snapshot.connection_name}"
            )
        if snapshot.state in {"monitoring", "paused", "stopped"}:
            self.empty_label.set_visible(False)

        if snapshot.last_error == "disk_write_failed":
            self.set_error(
                "Could not save session data. Measurement continues, but check free "
                "space and permissions for the local database."
            )
        elif snapshot.last_error in {
            "interface_missing",
            "permission_denied",
            "malformed_value",
            "io_error",
        }:
            self.set_error(
                "Traffic counters are unavailable "
                f"({snapshot.last_error}). Counting is paused and no other connection "
                "will be used."
            )
        else:
            self.clear_error()


__all__ = ["DashboardView"]
