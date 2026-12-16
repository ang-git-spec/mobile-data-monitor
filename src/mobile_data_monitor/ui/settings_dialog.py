"""Detection settings and usage-cycle controls.

The dialog edits the suspected-drop threshold and duration, the usage-cycle start
day, and offers baseline recalibration plus a confirmed cycle-usage reset that never
deletes session history.
"""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from ..constants import (  # noqa: E402
    DEFAULT_DROP_DURATION_SECONDS,
    DEFAULT_DROP_THRESHOLD_PERCENT,
)


class SettingsDialog(Gtk.Window):
    """Edit drop-detection settings and cycle configuration."""

    def __init__(
        self,
        parent: Gtk.Window | None = None,
        *,
        threshold_percent: int = DEFAULT_DROP_THRESHOLD_PERCENT,
        duration_seconds: int = DEFAULT_DROP_DURATION_SECONDS,
        start_day: int = 1,
        on_save: Callable[[int, int, int], None] | None = None,
        on_recalibrate: Callable[[], None] | None = None,
        on_reset_cycle: Callable[[], None] | None = None,
        confirm_reset: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(title="Detection and usage cycle settings")
        if parent is not None:
            self.set_transient_for(parent)
        self.set_modal(True)
        self.on_save = on_save
        self.on_recalibrate = on_recalibrate
        self.on_reset_cycle = on_reset_cycle
        self.confirm_reset = confirm_reset

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)

        heading = Gtk.Label(label="Speed-drop detection")
        heading.set_xalign(0)
        heading.add_css_class("view-title")
        box.append(heading)

        grid = Gtk.Grid(column_spacing=14, row_spacing=10)
        box.append(grid)

        threshold_label = Gtk.Label(label="Drop threshold (% of baseline)")
        threshold_label.set_xalign(0)
        self.threshold_spin = Gtk.SpinButton.new_with_range(1, 100, 5)
        self.threshold_spin.set_value(threshold_percent)
        grid.attach(threshold_label, 0, 0, 1, 1)
        grid.attach(self.threshold_spin, 1, 0, 1, 1)

        duration_label = Gtk.Label(label="Sustained duration (seconds)")
        duration_label.set_xalign(0)
        self.duration_spin = Gtk.SpinButton.new_with_range(30, 3_600, 30)
        self.duration_spin.set_value(duration_seconds)
        grid.attach(duration_label, 0, 1, 1, 1)
        grid.attach(self.duration_spin, 1, 1, 1, 1)

        start_label = Gtk.Label(label="Usage cycle start day (1–31)")
        start_label.set_xalign(0)
        self.start_day_spin = Gtk.SpinButton.new_with_range(1, 31, 1)
        self.start_day_spin.set_value(start_day)
        grid.attach(start_label, 0, 2, 1, 1)
        grid.attach(self.start_day_spin, 1, 2, 1, 1)

        hint = Gtk.Label(
            label=(
                "For months shorter than the chosen day the cycle boundary clamps "
                "to the last day of that month. Resetting the cycle counter does "
                "not delete sessions or samples."
            )
        )
        hint.set_xalign(0)
        hint.set_wrap(True)
        hint.add_css_class("empty-label")
        box.append(hint)

        secondary = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.recalibrate_button = Gtk.Button(label="Recalibrate baseline")
        self.recalibrate_button.connect(
            "clicked", lambda _button: self.recalibrate()
        )
        self.recalibrate_button.set_sensitive(on_recalibrate is not None)
        secondary.append(self.recalibrate_button)
        self.reset_cycle_button = Gtk.Button(label="Reset cycle usage")
        self.reset_cycle_button.add_css_class("destructive-action")
        self.reset_cycle_button.connect("clicked", lambda _button: self.reset_cycle())
        self.reset_cycle_button.set_sensitive(on_reset_cycle is not None)
        secondary.append(self.reset_cycle_button)
        box.append(secondary)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _button: self.destroy())
        actions.append(cancel)
        self.save_button = Gtk.Button(label="Save")
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", lambda _button: self.save())
        actions.append(self.save_button)
        box.append(actions)

        self.set_child(box)

    def values(self) -> tuple[int, int, int]:
        """Return ``(threshold_percent, duration_seconds, start_day)``."""
        return (
            int(self.threshold_spin.get_value()),
            int(self.duration_spin.get_value()),
            int(self.start_day_spin.get_value()),
        )

    def save(self) -> tuple[int, int, int]:
        """Invoke the save callback with the editor values and close."""
        values = self.values()
        if self.on_save is not None:
            self.on_save(*values)
        self.destroy()
        return values

    def recalibrate(self) -> bool:
        """Invoke baseline recalibration; returns False when unavailable."""
        if self.on_recalibrate is None:
            return False
        self.on_recalibrate()
        return True

    def reset_cycle(self) -> bool:
        """Reset cycle usage after the optional confirmation callback."""
        if self.on_reset_cycle is None:
            return False
        if self.confirm_reset is not None and not self.confirm_reset():
            return False
        self.on_reset_cycle()
        return True


__all__ = ["SettingsDialog"]
