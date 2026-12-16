"""Recovery prompt shown at startup for an unfinished session.

The dialog offers exactly the two documented outcomes: resume the same measurement or
finalize it at the last durable checkpoint. Closing the window leaves the session
interrupted so the user can decide later.
"""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from ..domain.units import format_duration, format_gb, format_local_timestamp  # noqa: E402


class RecoveryDialog(Gtk.Window):
    """Resume-or-Finalize prompt for one interrupted session."""

    def __init__(
        self,
        parent: Gtk.Window | None,
        candidate,
        on_resume: Callable[[], None] | None = None,
        on_finalize: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(title="Unfinished session found")
        self.candidate = candidate
        self.on_resume = on_resume
        self.on_finalize = on_finalize
        self._choice: str | None = None
        if parent is not None:
            self.set_transient_for(parent)
        self.set_modal(True)
        self.set_default_size(520, -1)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(22)
        box.set_margin_bottom(22)
        box.set_margin_start(22)
        box.set_margin_end(22)

        heading = Gtk.Label(label="Unfinished session found")
        heading.set_xalign(0)
        heading.add_css_class("view-title")
        box.append(heading)

        explanation = Gtk.Label(
            label=(
                "A previous session was interrupted. Resume it to keep counting, or "
                "finalize it at the last saved checkpoint."
            )
        )
        explanation.set_xalign(0)
        explanation.set_wrap(True)
        box.append(explanation)

        grid = Gtk.Grid(column_spacing=14, row_spacing=8)
        box.append(grid)
        session = candidate.session
        details = (
            ("Started", format_local_timestamp(session.started_at_utc)),
            ("Last checkpoint", format_local_timestamp(candidate.checkpoint_at_utc)),
            ("Preserved duration", format_duration(candidate.duration_seconds)),
            ("Preserved usage", format_gb(candidate.total_bytes)),
            (
                "Unmeasured gap",
                format_duration(candidate.gap_seconds()),
            ),
        )
        for row_index, (title, value) in enumerate(details):
            title_label = Gtk.Label(label=title)
            title_label.set_xalign(0)
            title_label.add_css_class("metric-title")
            value_label = Gtk.Label(label=value)
            value_label.set_xalign(0)
            value_label.set_selectable(True)
            grid.attach(title_label, 0, row_index, 1, 1)
            grid.attach(value_label, 1, row_index, 1, 1)

        note = Gtk.Label(
            label=(
                "Resuming re-baselines the network counters so usage during the "
                "downtime is not counted, and the gap is excluded from duration."
            )
        )
        note.set_xalign(0)
        note.set_wrap(True)
        note.add_css_class("empty-label")
        box.append(note)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        self.finalize_button = Gtk.Button(label="Finalize at checkpoint")
        self.finalize_button.connect("clicked", lambda _button: self.choose_finalize())
        buttons.append(self.finalize_button)
        self.resume_button = Gtk.Button(label="Resume session")
        self.resume_button.add_css_class("suggested-action")
        self.resume_button.connect("clicked", lambda _button: self.choose_resume())
        buttons.append(self.resume_button)
        box.append(buttons)

        self.set_child(box)

    @property
    def choice(self) -> str | None:
        """Return ``resume`` or ``finalize`` once a button was pressed."""
        return self._choice

    def choose_resume(self) -> None:
        """Select Resume, close the dialog, and invoke the callback once."""
        if self._choice is not None:
            return
        self._choice = "resume"
        self.destroy()
        if self.on_resume is not None:
            self.on_resume()

    def choose_finalize(self) -> None:
        """Select Finalize, close the dialog, and invoke the callback once."""
        if self._choice is not None:
            return
        self._choice = "finalize"
        self.destroy()
        if self.on_finalize is not None:
            self.on_finalize()


__all__ = ["RecoveryDialog"]
