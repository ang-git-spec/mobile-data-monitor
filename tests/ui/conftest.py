"""GTK display fixtures for UI tests."""

from __future__ import annotations

import os

import pytest


def require_display_or_skip() -> None:
    """Skip optional UI tests without a display, but fail when the CI gate is armed."""
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return
    if os.environ.get("MDM_REQUIRE_DISPLAY") == "1":
        pytest.fail(
            "A display is required (MDM_REQUIRE_DISPLAY=1) but DISPLAY/WAYLAND_DISPLAY is unset."
        )
    pytest.skip("No GTK display available; run under xvfb-run for UI tests.")


@pytest.fixture(scope="session")
def gtk():
    """Import and return the GTK 4 namespace, skipping when no display exists."""
    require_display_or_skip()
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, Gtk

    if Gdk.Display.get_default() is None:
        require_display_or_skip()
    Gtk.init()
    return Gtk


@pytest.fixture(scope="session")
def gtk_application(gtk):
    """One registered ``Gtk.Application`` shared by every UI test window.

    Registering several GApplication instances in one process is not supported by
    GIO and crashes GTK on teardown, so tests reuse this one.
    """
    application = gtk.Application(
        application_id="io.github.mobiledatamonitor.TestSuite"
    )
    application.register(None)
    yield application
