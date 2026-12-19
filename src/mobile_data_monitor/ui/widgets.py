"""Small reusable GTK widgets for connection selection and status copy."""

from __future__ import annotations

from typing import Callable, Sequence

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from ..services.network_manager import ConnectionInfo  # noqa: E402


class ConnectionSelector(Gtk.Box):
    """Explicit hotspot selector that never selects or starts on its own."""

    def __init__(
        self,
        on_designate: Callable[[ConnectionInfo], None] | None = None,
        on_refresh: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("connection-selector")
        self._connections: list[ConnectionInfo] = []
        self._on_designate = on_designate
        self._show_all_interfaces = False

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.dropdown = Gtk.DropDown.new_from_strings(
            ["Choose a connection explicitly…"]
        )
        self.dropdown.set_hexpand(True)
        self.dropdown.connect("notify::selected", self._selection_changed)
        row.append(self.dropdown)

        self.refresh_button = Gtk.Button(label="Refresh")
        self.refresh_button.connect(
            "clicked", lambda _button: on_refresh() if on_refresh else None
        )
        row.append(self.refresh_button)

        self.designate_button = Gtk.Button(label="Designate as hotspot")
        self.designate_button.add_css_class("suggested-action")
        self.designate_button.set_sensitive(False)
        self.designate_button.connect("clicked", self._designate_clicked)
        row.append(self.designate_button)
        self.append(row)

        self.suggestion_label = Gtk.Label(label="")
        self.suggestion_label.set_xalign(0)
        self.suggestion_label.set_wrap(True)
        self.suggestion_label.add_css_class("empty-label")
        self.append(self.suggestion_label)

        self.excluded_label = Gtk.Label(label="")
        self.excluded_label.set_xalign(0)
        self.excluded_label.set_wrap(True)
        self.excluded_label.add_css_class("warning-label")
        self.excluded_label.set_visible(False)
        self.append(self.excluded_label)

        self.designation_warning_label = Gtk.Label(label="")
        self.designation_warning_label.set_xalign(0)
        self.designation_warning_label.set_wrap(True)
        self.designation_warning_label.add_css_class("warning-label")
        self.designation_warning_label.set_visible(False)
        self.append(self.designation_warning_label)

        self.host_scope_label = Gtk.Label(
            label=(
                "Scope: Mobile Data Monitor measures only this computer's own "
                "traffic on the designated hotspot interface. Traffic from other "
                "phones, tablets, or computers sharing the same hotspot is out of "
                "scope. Wired, VPN, virtual, bridge, bond, and loopback connections "
                "are excluded."
            )
        )
        self.host_scope_label.set_xalign(0)
        self.host_scope_label.set_wrap(True)
        self.host_scope_label.add_css_class("scope-label")
        self.append(self.host_scope_label)

    @property
    def connections(self) -> list[ConnectionInfo]:
        """Return the last discovered connections."""
        return list(self._connections)

    @property
    def selected_connection(self) -> ConnectionInfo | None:
        """Return the explicitly selected connection, never a default guess."""
        selected = self.dropdown.get_selected()
        index = int(selected) - 1
        if index < 0 or index >= len(self._connections):
            return None
        return self._connections[index]

    def set_connections(
        self,
        connections: Sequence[ConnectionInfo],
        designated_id: int | None = None,
    ) -> None:
        """Show discovered connections without auto-selecting a hotspot."""
        self._connections = list(connections)
        labels = ["Choose a connection explicitly…"]
        if not self._connections:
            labels.append("No connections discovered")
        else:
            for connection in self._connections:
                suffix = ""
                if connection.is_hotspot_candidate:
                    suffix = " — suggested (unconfirmed)"
                elif connection.exclusion_reason:
                    suffix = f" — {connection.exclusion_reason}"
                labels.append(f"{connection.display_name}{suffix}")
        self.dropdown.set_model(Gtk.StringList.new(labels))
        designated_index = next(
            (
                index
                for index, connection in enumerate(self._connections)
                if designated_id is not None and connection.connection_id == designated_id
            ),
            None,
        )
        # The first row is a deliberate placeholder: no hotspot is ever auto-selected.
        self.dropdown.set_selected(
            0 if designated_index is None else designated_index + 1
        )
        self._update_guidance()

    def set_designated(self, connection_id: int | None) -> None:
        """Select the saved designation without treating it as a new choice."""
        index = next(
            (
                index
                for index, connection in enumerate(self._connections)
                if connection.connection_id == connection_id
            ),
            None,
        )
        self.dropdown.set_selected(0 if index is None else index + 1)
        self._update_guidance()

    def set_error(self, message: str | None) -> None:
        """Show a selector-level warning or clear it."""
        if message:
            self.excluded_label.set_text(message)
            self.excluded_label.set_visible(True)
        else:
            self._update_guidance()

    def set_show_all_interfaces(self, enabled: bool) -> None:
        """Allow explicitly designating non-Wi-Fi interfaces, with a warning."""
        self._show_all_interfaces = bool(enabled)
        self._selection_changed(self.dropdown, None)

    def _selection_changed(self, _dropdown: Gtk.DropDown, _param) -> None:
        connection = self.selected_connection
        self.designate_button.set_sensitive(
            connection is not None
            and (not connection.is_excluded or self._show_all_interfaces)
        )
        self._update_guidance()

    def _update_guidance(self) -> None:
        candidates = [c for c in self._connections if c.is_hotspot_candidate]
        excluded = [c for c in self._connections if c.is_excluded]
        if candidates:
            self.suggestion_label.set_text(
                "Suggested Wi-Fi hotspots are advisory and unconfirmed. "
                "Choose one explicitly before starting."
            )
        elif self._connections:
            self.suggestion_label.set_text(
                "No Wi-Fi hotspot candidate was found. Select a connection explicitly "
                "only after confirming it is the phone hotspot."
            )
        else:
            self.suggestion_label.set_text(
                "No connections discovered. NetworkManager must be running to start."
            )
        selected = self.selected_connection
        if selected is None:
            self.designation_warning_label.set_visible(False)
        elif not selected.is_hotspot_candidate:
            self.designation_warning_label.set_text(
                f"{selected.display_name} is not a confirmed phone hotspot. "
                "If you designate it, non-hotspot traffic may be counted."
            )
            self.designation_warning_label.set_visible(True)
        else:
            self.designation_warning_label.set_text(
                f"Designating {selected.display_name} counts only its interface. "
                "If it is not the phone hotspot, non-hotspot traffic may be counted."
            )
            self.designation_warning_label.set_visible(True)

        if selected is not None and selected.is_excluded:
            if self._show_all_interfaces:
                self.excluded_label.set_text(
                    f"Advanced: {selected.display_name} is not a Wi-Fi hotspot "
                    "interface. You may designate it explicitly, but counting still "
                    "uses only that interface; nothing else is ever added."
                )
            else:
                self.excluded_label.set_text(
                    f"{selected.display_name} is excluded from hotspot candidacy. "
                    "Enable 'Show all interfaces' in Detection settings to designate "
                    "it explicitly."
                )
            self.excluded_label.set_visible(True)
        elif excluded:
            names = ", ".join(connection.display_name for connection in excluded)
            self.excluded_label.set_text(f"Excluded from hotspot candidacy: {names}")
            self.excluded_label.set_visible(True)
        else:
            self.excluded_label.set_visible(False)

    def _designate_clicked(self, _button: Gtk.Button) -> None:
        connection = self.selected_connection
        if connection is not None and self._on_designate is not None:
            self._on_designate(connection)


__all__ = ["ConnectionSelector"]
