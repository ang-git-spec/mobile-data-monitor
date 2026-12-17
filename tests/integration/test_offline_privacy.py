"""Offline/privacy verification: no outbound sockets and no telemetry client (T130)."""

from __future__ import annotations

import socket
from pathlib import Path

from fakes import FakeClock, FakeTrafficSource, make_connection

from mobile_data_monitor.services.session_service import SessionService

SOURCE_ROOT = Path(__file__).resolve().parents[2] / "src" / "mobile_data_monitor"
FORBIDDEN_SNIPPETS = (
    "import requests",
    "import httpx",
    "import urllib.request",
    "from urllib.request",
    "import http.client",
    "import telemetry",
    "import analytics",
    "sentry_sdk",
    "posthog",
    "google_analytics",
    "update_check",
    "crash_report",
)


def test_source_tree_has_no_telemetry_or_update_client() -> None:
    offenders: list[str] = []
    for path in SOURCE_ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for snippet in FORBIDDEN_SNIPPETS:
            if snippet in text:
                offenders.append(f"{path.relative_to(SOURCE_ROOT)}: {snippet}")
    assert offenders == []


def test_fake_monitoring_session_opens_no_outbound_socket(
    repository, monkeypatch
) -> None:
    attempts: list[object] = []

    def deny_connect(self, address, *args, **kwargs):
        attempts.append(address)
        raise AssertionError(f"outbound socket attempted: {address!r}")

    def deny_create_connection(address, *args, **kwargs):
        attempts.append(address)
        raise AssertionError(f"outbound connection attempted: {address!r}")

    def deny_getaddrinfo(*args, **kwargs):
        attempts.append(args)
        raise AssertionError(f"DNS lookup attempted: {args!r}")

    monkeypatch.setattr(socket.socket, "connect", deny_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", deny_connect)
    monkeypatch.setattr(socket, "create_connection", deny_create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", deny_getaddrinfo)

    clock = FakeClock()
    connection = repository.insert_connection(make_connection(id=None))
    service = SessionService(
        repository,
        FakeTrafficSource(
            clock=clock, initial_rx=0, initial_tx=0, rx_step=250_000, tx_step=125_000
        ),
        clock,
    )
    service.start(connection)
    for _ in range(125):
        clock.advance(1)
        service.tick()
    service.stop()

    assert attempts == []


def test_only_local_dbus_and_sysfs_adapters_are_used() -> None:
    network_manager = (SOURCE_ROOT / "services" / "network_manager.py").read_text(
        encoding="utf-8"
    )
    traffic_source = (SOURCE_ROOT / "services" / "traffic_source.py").read_text(
        encoding="utf-8"
    )
    assert "Gio.DBusProxy" in network_manager
    assert "statistics" in traffic_source
    assert "socket" not in network_manager
    assert "socket" not in traffic_source
