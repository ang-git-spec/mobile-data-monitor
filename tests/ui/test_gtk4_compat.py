"""GTK 4 compatibility: no GTK 3 dialog APIs and no layout/focus warnings.

The warning check runs a child GTK process so Gtk-WARNING/Gtk-CRITICAL diagnostics
go to its captured stderr instead of the pytest process.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from fakes import make_connection

pytestmark = pytest.mark.xvfb

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = PROJECT_ROOT / "src" / "mobile_data_monitor"

HARNESS = """
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

Gtk.init()

from fakes import make_connection, make_session
from mobile_data_monitor.domain.models import AlertRule
from mobile_data_monitor.services.migrations import run_migrations
from mobile_data_monitor.services.repository import Repository, open_connection
from mobile_data_monitor.ui.alerts_view import AlertsView
from mobile_data_monitor.ui.correlation_view import CorrelationView
from mobile_data_monitor.ui.dashboard_view import DashboardView
from mobile_data_monitor.ui.history_view import HistoryView
from mobile_data_monitor.ui.main_window import MainWindow

context = GLib.MainContext.default()

def spin(milliseconds=100):
    loop = GLib.MainLoop()
    GLib.timeout_add(milliseconds, loop.quit)
    loop.run()

connection = open_connection(":memory:")
run_migrations(connection)
repository = Repository(connection)
stored = repository.insert_connection(make_connection(id=None))
for index in range(40):
    repository.insert_session(
        make_session(id=None, connection_id=stored.id, state="completed",
                     started_at_utc=f"2026-12-14T{index % 24:02d}:00:00Z",
                     ended_at_utc=f"2026-12-14T{index % 24:02d}:10:00Z")
    )
for index in range(4):
    repository.insert_alert_rule(
        AlertRule(
            threshold_bytes=(index + 1) * 1_000_000_000,
            period="day",
            created_at_utc="2026-12-14T16:00:00Z",
            updated_at_utc="2026-12-14T16:00:00Z",
        )
    )

application = Gtk.Application(
    application_id="io.github.mobiledatamonitor.CompatHarness"
)
application.register(None)
dashboard = DashboardView()
history = HistoryView(repository)
alerts = AlertsView(repository)
correlation = CorrelationView(repository)
window = MainWindow(
    application,
    dashboard,
    on_start=lambda: None,
    on_stop=lambda: None,
    history=history,
    alerts=alerts,
    correlation=correlation,
)
window.set_default_size(1024, 600)
window.present()
spin(200)

for name in ("history", "alerts", "correlation", "dashboard", "history"):
    window.stack.set_visible_child_name(name)
    spin(120)

for _ in range(5):
    alerts.rules_list.select_row(alerts.rules_list.get_row_at_index(0))
    spin(60)
    alerts.refresh()
    spin(60)

for _ in range(5):
    history.reload()
    spin(60)

window.destroy()
spin(80)
"""


def _run_harness() -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(PROJECT_ROOT / "src"), str(PROJECT_ROOT / "tests" / "fixtures")]
    )
    # A headless X server has no accessibility bus, so GTK would log an
    # unrelated Gtk-WARNING. Disabling accessibility keeps the assertion focused
    # on layout and focus warnings (the ones this test exists to catch).
    env.setdefault("GTK_A11Y", "none")
    return subprocess.run(
        [sys.executable, "-c", HARNESS],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_no_gtk3_only_dialog_api_remains_in_source() -> None:
    offenders = [
        str(path.relative_to(PROJECT_ROOT))
        for path in SOURCE_ROOT.rglob("*.py")
        if "format_secondary_text" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_mid_session_and_close_dialogs_construct_with_secondary_text(
    gtk, gtk_application, repository
) -> None:
    from mobile_data_monitor.app import MobileDataMonitorApp
    from mobile_data_monitor.ui.dashboard_view import DashboardView
    from mobile_data_monitor.ui.main_window import MainWindow

    app = MobileDataMonitorApp(repository=repository)
    window = MainWindow(
        gtk_application,
        DashboardView(),
        on_start=lambda: None,
        on_stop=lambda: None,
    )
    app._window = window
    try:
        app._confirm_mid_session_change(make_connection())
        assert app._pending_dialog is not None
        assert app._pending_dialog.get_property("secondary-text")
        app._pending_dialog.destroy()
        app._pending_dialog = None

        app._show_close_warning()
        assert app._pending_dialog is not None
        assert app._pending_dialog.get_property("secondary-text")
        app._pending_dialog.destroy()
        app._pending_dialog = None
    finally:
        window.destroy()


def test_navigation_and_refresh_emit_no_layout_or_focus_warnings() -> None:
    result = _run_harness()
    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert "Trying to measure" not in combined, combined
    assert "gtk_widget_set_focus_child" not in combined, combined
    assert "Gtk-CRITICAL" not in combined, combined
    assert "Gtk-WARNING" not in combined, combined
