"""Render the four main tabs to PNG files under ``docs/screenshots/``.

This is a developer tool, not part of the application. It builds each view with
representative in-memory data, applies the real ``style.css``, presents it on the
current display, and snapshots the widget through GTK's own renderer. Run it with:

    PYTHONPATH=src .venv/bin/python scripts/capture_screenshots.py
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")

from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

from mobile_data_monitor.domain.models import (  # noqa: E402
    AlertEvent,
    AlertRule,
    Connection,
    Session,
    SpeedDropEvent,
    UsageSample,
)
from mobile_data_monitor.domain.periods import Period  # noqa: E402
from mobile_data_monitor.services.alert_service import AlertService  # noqa: E402
from mobile_data_monitor.services.clock import SystemClock  # noqa: E402
from mobile_data_monitor.services.migrations import run_migrations  # noqa: E402
from mobile_data_monitor.services.network_manager import ConnectionInfo  # noqa: E402
from mobile_data_monitor.services.repository import (  # noqa: E402
    Repository,
    open_connection,
)
from mobile_data_monitor.services.session_service import LiveSnapshot  # noqa: E402
from mobile_data_monitor.ui.alerts_view import AlertsView  # noqa: E402
from mobile_data_monitor.ui.correlation_view import CorrelationView  # noqa: E402
from mobile_data_monitor.ui.dashboard_view import DashboardView  # noqa: E402
from mobile_data_monitor.ui.history_view import HistoryView  # noqa: E402

TZ = ZoneInfo("America/New_York")
NOW = "2026-12-14T21:00:00Z"  # 16:00 local in New York
OUTPUT = Path(__file__).resolve().parents[1] / "docs" / "screenshots"
WIDTH = 1280


def _spin(milliseconds: int = 250) -> None:
    loop = GLib.MainLoop()
    GLib.timeout_add(milliseconds, loop.quit)
    loop.run()


def _load_css() -> None:
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-application-prefer-dark-theme", True)
    provider = Gtk.CssProvider()
    css = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "mobile_data_monitor"
        / "ui"
        / "style.css"
    )
    provider.load_from_data(css.read_bytes())
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def _render(window: Gtk.Window, _widget: Gtk.Widget, name: str) -> Path:
    # Snapshot the window, not just the view, so the dark window background is
    # opaque in the PNG (a transparent background would look broken on GitHub).
    width = max(WIDTH, window.get_width())
    height = window.get_height()
    paintable = Gtk.WidgetPaintable.new(window)
    snapshot = Gtk.Snapshot()
    paintable.snapshot(snapshot, width, height)
    node = snapshot.to_node()
    renderer = window.get_renderer()
    texture = renderer.render_texture(node, Graphene.Rect().init(0, 0, width, height))
    destination = OUTPUT / f"{name}.png"
    texture.save_to_png(str(destination))
    return destination


def _present(application, widget, name: str) -> Path:
    window = Gtk.Window(application=application)
    window.set_child(widget)
    window.set_default_size(WIDTH, 800)
    window.present()
    _spin()
    try:
        return _render(window, widget, name)
    finally:
        window.destroy()
        _spin(100)


def _repository() -> Repository:
    connection = open_connection(":memory:")
    run_migrations(connection)
    return Repository(connection)


def _connection(repository, name: str, uuid: str, device_type: str = "wifi"):
    return repository.insert_connection(
        Connection(
            identity_key=f"uuid:{uuid}|ssid:{name}",
            device_type=device_type,
            display_name=name,
            interface_name="wlan0" if device_type == "wifi" else "enp0s31f6",
            nm_uuid=uuid,
            ssid=name,
            first_seen_at_utc=NOW,
            last_seen_at_utc=NOW,
            created_at_utc=NOW,
            updated_at_utc=NOW,
        )
    )


def _session(repository, connection_id: int, started: str, ended: str, rx: int, tx: int):
    return repository.insert_session(
        Session(
            connection_id=connection_id,
            started_at_utc=started,
            ended_at_utc=ended,
            created_at_utc=started,
            updated_at_utc=ended,
            state="completed",
            duration_seconds=1_800,
            rx_bytes=rx,
            tx_bytes=tx,
        )
    )


def _sample(repository, session_id: int, at: str, rx: int, tx: int) -> None:
    repository.insert_usage_sample(
        UsageSample(
            session_id=session_id,
            sampled_at_utc=at,
            interval_seconds=60,
            rx_bytes_cumulative=rx,
            tx_bytes_cumulative=tx,
            rx_delta_bytes=rx,
            tx_delta_bytes=tx,
            down_mbps=18.0,
            up_mbps=2.0,
            link_quality=73,
        )
    )


def _seed(repository):
    eucalipto = _connection(
        repository, "eucalipto", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    )
    merkabah = _connection(
        repository, "MERKABAH 1", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    )
    first = _session(
        repository,
        eucalipto.id,
        "2026-12-14T16:00:00Z",
        "2026-12-14T16:30:00Z",
        12_500_000_000,
        3_200_000_000,
    )
    _sample(repository, first.id, "2026-12-14T16:30:00Z", 12_500_000_000, 3_200_000_000)
    second = _session(
        repository,
        merkabah.id,
        "2026-12-14T18:00:00Z",
        "2026-12-14T18:20:00Z",
        4_800_000_000,
        1_100_000_000,
    )
    _sample(repository, second.id, "2026-12-14T18:20:00Z", 4_800_000_000, 1_100_000_000)
    repository.insert_speed_drop(
        SpeedDropEvent(
            session_id=second.id,
            connection_id=merkabah.id,
            direction="down",
            started_at_utc="2026-12-14T18:10:00Z",
            observed_mbps=2.4,
            baseline_mbps=19.6,
            cycle_usage_bytes=4_800_000_000,
            link_quality=73,
            created_at_utc="2026-12-14T18:10:00Z",
        )
    )

    stored_rules = [
        repository.insert_alert_rule(rule)
        for rule in (
            AlertRule(
                threshold_bytes=5_000_000_000,
                period="day",
                metric="total",
                created_at_utc=NOW,
                updated_at_utc=NOW,
            ),
            AlertRule(
                threshold_bytes=20_000_000_000,
                period="week",
                metric="download",
                created_at_utc=NOW,
                updated_at_utc=NOW,
            ),
            AlertRule(
                threshold_bytes=50_000_000_000,
                period="month",
                metric="upload",
                enabled=0,
                created_at_utc=NOW,
                updated_at_utc=NOW,
            ),
        )
    ]
    repository.insert_alert_event(
        AlertEvent(
            rule_id=stored_rules[0].id,
            fired_at_utc="2026-12-14T19:00:00Z",
            period_key="day:2026-12-14",
            usage_bytes=5_400_000_000,
        )
    )
    repository.insert_alert_event(
        AlertEvent(
            rule_id=stored_rules[1].id,
            fired_at_utc="2026-12-14T20:05:00Z",
            period_key="week:2026-W51",
            usage_bytes=21_300_000_000,
        )
    )

    for index, usage in enumerate(
        (5_000_000_000, 11_000_000_000, 18_000_000_000, 24_000_000_000)
    ):
        repository.insert_speed_drop(
            SpeedDropEvent(
                session_id=first.id,
                connection_id=eucalipto.id,
                direction="down" if index % 2 == 0 else "up",
                started_at_utc=f"2026-12-14T1{index + 1}:00:00Z",
                observed_mbps=2.0 + index,
                baseline_mbps=18.0,
                cycle_usage_bytes=usage,
                link_quality=70 if index % 2 == 0 else None,
                created_at_utc=f"2026-12-14T1{index + 1}:00:00Z",
            )
        )
    return eucalipto, merkabah, first, second, stored_rules


def main() -> int:
    _load_css()
    application = Gtk.Application(
        application_id="io.github.mobiledatamonitor.ScreenshotCapture"
    )
    application.register(None)
    repository = _repository()
    try:
        eucalipto, merkabah, first, second, rules = _seed(repository)
        OUTPUT.mkdir(parents=True, exist_ok=True)

        dashboard = DashboardView()
        dashboard.set_connection_name("eucalipto")
        dashboard.set_connections(
            [
                ConnectionInfo(
                    connection_id=eucalipto.id,
                    display_name="eucalipto",
                    device_type="wifi",
                    interface_name="wlan0",
                    ssid="eucalipto",
                    state="available",
                    is_hotspot_candidate=True,
                    link_quality=73,
                ),
                ConnectionInfo(
                    connection_id=merkabah.id,
                    display_name="MERKABAH 1",
                    device_type="wifi",
                    interface_name="wlan0",
                    ssid="MERKABAH 1",
                    state="available",
                    is_hotspot_candidate=True,
                ),
            ],
            eucalipto.id,
        )
        dashboard.update_from_snapshot(
            LiveSnapshot(
                state="monitoring",
                connection_name="eucalipto",
                duration_seconds=754,
                rx_bytes=1_500_000_000,
                tx_bytes=500_000_000,
                down_mbps=12.5,
                up_mbps=1.25,
                baseline_down_mbps=20.0,
                baseline_up_mbps=2.0,
                baseline_observation_seconds=720,
                baseline_sample_count=12,
                link_quality=73,
            )
        )
        print(_present(application, dashboard, "dashboard"))

        history = HistoryView(repository, timezone=TZ, now_provider=lambda: NOW)
        history.set_period(Period("day", date(2026, 12, 14), TZ))
        history.show_session(second.id)
        print(_present(application, history, "history"))

        alerts = AlertsView(
            repository, AlertService(repository, clock=SystemClock())
        )
        alerts.select_rule(rules[0].id)
        print(_present(application, alerts, "alerts"))

        correlation = CorrelationView(repository, tz=TZ, now_provider=lambda: NOW)
        print(_present(application, correlation, "correlation"))
    finally:
        repository.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
