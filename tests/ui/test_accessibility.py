"""Accessibility gate: WCAG 2.1 AA contrast and keyboard operability (T141)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.xvfb

CSS_PATH = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "mobile_data_monitor"
    / "ui"
    / "style.css"
)
WINDOW_BACKGROUND = "#111418"
AA_NORMAL_TEXT = 4.5


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    text = value.strip().lstrip("#")
    return tuple(int(text[index : index + 2], 16) for index in (0, 2, 4))


def _luminance(value: str) -> float:
    channels = []
    for raw in _hex_to_rgb(value):
        channel = raw / 255
        channels.append(
            channel / 12.92
            if channel <= 0.03928
            else ((channel + 0.055) / 1.055) ** 2.4
        )
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(foreground: str, background: str) -> float:
    """Return the WCAG 2.1 contrast ratio between two hex colors."""
    first = _luminance(foreground)
    second = _luminance(background)
    lighter, darker = max(first, second), min(first, second)
    return (lighter + 0.05) / (darker + 0.05)


def _color_pairs(css_text: str) -> list[tuple[str, str, str]]:
    pairs: list[tuple[str, str, str]] = []
    for selector, declarations in re.findall(r"([^{}]+)\{([^{}]*)\}", css_text):
        text = declarations
        color = re.search(r"(?:^|;)\s*color:\s*(#[0-9a-fA-F]{6})", text)
        background = re.search(
            r"background-color:\s*(#[0-9a-fA-F]{6})", text
        )
        if color and background:
            pairs.append((selector.strip(), color.group(1), background.group(1)))
        elif color:
            pairs.append((selector.strip(), color.group(1), WINDOW_BACKGROUND))
    return pairs


def test_every_css_foreground_background_pair_meets_wcag_aa() -> None:
    pairs = _color_pairs(CSS_PATH.read_text(encoding="utf-8"))
    assert len(pairs) >= 10
    failures = [
        f"{selector}: {foreground} on {background} = "
        f"{contrast_ratio(foreground, background):.2f}:1"
        for selector, foreground, background in pairs
        if contrast_ratio(foreground, background) < AA_NORMAL_TEXT
    ]
    assert failures == []


def test_contrast_calculation_matches_known_values() -> None:
    # Black on white is the maximum 21:1; identical colors are 1:1.
    assert contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0, abs=0.01)
    assert contrast_ratio("#111418", "#111418") == pytest.approx(1.0)


def _interactive_widgets(widget):
    from gi.repository import Gtk

    if isinstance(
        widget,
        (
            Gtk.Button,
            Gtk.ToggleButton,
            Gtk.Entry,
            Gtk.SpinButton,
            Gtk.DropDown,
            Gtk.Switch,
            Gtk.CheckButton,
        ),
    ):
        yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from _interactive_widgets(child)
        child = child.get_next_sibling()


def _drain_events() -> None:
    from gi.repository import GLib

    context = GLib.MainContext.default()
    while context.pending():
        context.iteration(False)


def test_primary_controls_are_keyboard_focusable_and_activatable(gtk) -> None:
    from gi.repository import Gtk

    from mobile_data_monitor.ui.dashboard_view import DashboardView

    calls: list[str] = []
    view = DashboardView(on_settings=lambda: calls.append("settings"))
    window = Gtk.Window()
    window.set_child(view)
    window.present()
    _drain_events()
    try:
        controls = list(_interactive_widgets(view))
        assert controls
        for control in controls:
            assert control.get_can_focus(), f"{control} is not keyboard focusable"

        # Focusability is asserted above. The focus chain must accept the
        # control, and its activation signal (what Enter/Space emits) must run
        # the action without any pointer involvement.
        view.settings_button.grab_focus()
        assert window.get_focus() is view.settings_button
        view.settings_button.emit("clicked")
        assert calls == ["settings"]
    finally:
        window.destroy()


def test_main_window_navigation_is_keyboard_operable(
    gtk, gtk_application
) -> None:
    from mobile_data_monitor.ui.dashboard_view import DashboardView
    from mobile_data_monitor.ui.main_window import MainWindow

    started: list[str] = []
    window = MainWindow(
        gtk_application,
        DashboardView(),
        on_start=lambda: started.append("start"),
        on_stop=lambda: started.append("stop"),
    )
    window.present()
    _drain_events()
    try:
        from fakes import make_connection

        window.set_connection(make_connection())
        for control in (
            window.start_button,
            window.stop_button,
            window.dashboard_toggle,
        ):
            assert control.get_can_focus()
        window.start_button.grab_focus()
        assert window.get_focus() is window.start_button
        window.start_button.emit("clicked")
        assert started == ["start"]
    finally:
        window.destroy()
