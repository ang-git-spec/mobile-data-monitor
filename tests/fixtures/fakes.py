"""Shared deterministic test doubles.

These fakes never touch the real filesystem, D-Bus, or kernel counters. They are imported by
tests through the ``tests/fixtures`` path added in ``tests/conftest.py``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable, Sequence

from mobile_data_monitor.domain.models import Connection
from mobile_data_monitor.domain.units import format_utc


class FakeClock:
    """Deterministic clock with independent monotonic, boottime, and wall sources."""

    def __init__(
        self,
        monotonic: float = 1_000.0,
        boottime: float | None = None,
        wall: datetime | None = None,
    ) -> None:
        self._monotonic = monotonic
        self._boottime = monotonic if boottime is None else boottime
        self._wall = wall or datetime(2026, 12, 14, 16, 0, 0, tzinfo=timezone.utc)

    def monotonic(self) -> float:
        return self._monotonic

    def boottime(self) -> float:
        return self._boottime

    def wall_time(self) -> datetime:
        return self._wall

    def now_utc_iso(self) -> str:
        return format_utc(self._wall)

    def advance(self, seconds: float) -> None:
        """Advance monotonic, boottime, and wall time together."""
        self._monotonic += seconds
        self._boottime += seconds
        self._wall += timedelta(seconds=seconds)

    def set_wall(self, wall: datetime) -> None:
        """Change only wall-clock time, simulating a manual clock correction."""
        self._wall = wall

    def advance_suspend(self, seconds: float) -> None:
        """Advance boottime and wall time but not monotonic time, simulating suspend."""
        self._boottime += seconds
        self._wall += timedelta(seconds=seconds)


class FakeTrafficSource:
    """Scriptable replacement for the sysfs counter adapter."""

    def __init__(
        self,
        clock: FakeClock | None = None,
        initial_rx: int = 0,
        initial_tx: int = 0,
        rx_step: int = 0,
        tx_step: int = 0,
        script: Sequence[object] | None = None,
        counters_by_interface: dict[str, tuple[int, int]] | None = None,
        steps_by_interface: dict[str, tuple[int, int]] | None = None,
    ) -> None:
        self.clock = clock
        self.read_count = 0
        self.interfaces_read: list[str] = []
        self._rx = initial_rx
        self._tx = initial_tx
        self.rx_step = rx_step
        self.tx_step = tx_step
        self._initial_rx = initial_rx
        self._initial_tx = initial_tx
        self._script: list[object] = list(script or [])
        self._interface_counters = dict(counters_by_interface or {})
        self._interface_steps = dict(steps_by_interface or {})
        self._interface_reads: dict[str, int] = {
            name: 0 for name in self._interface_counters
        }

    def read_counters(self, interface_name: str = "wlan0"):
        """Return the next scripted counter value or raise a scripted exception."""
        from mobile_data_monitor.services.traffic_source import CounterSample

        self.read_count += 1
        self.interfaces_read.append(interface_name)
        now = self.clock.boottime() if self.clock is not None else float(self.read_count)
        if self._interface_counters:
            if interface_name not in self._interface_counters:
                from mobile_data_monitor.services.traffic_source import InterfaceMissingError

                raise InterfaceMissingError(f"{interface_name} is missing")
            reads = self._interface_reads.get(interface_name, 0)
            base_rx, base_tx = self._interface_counters[interface_name]
            rx_step, tx_step = self._interface_steps.get(interface_name, (0, 0))
            self._interface_reads[interface_name] = reads + 1
            return CounterSample(
                interface_name,
                int(base_rx + rx_step * reads),
                int(base_tx + tx_step * reads),
                now,
            )
        if self._script:
            item = self._script.pop(0)
            if isinstance(item, BaseException):
                raise item
            if isinstance(item, CounterSample):
                return replace(item, interface_name=interface_name, read_at_monotonic=now)
            if isinstance(item, tuple) and len(item) == 2:
                self._rx, self._tx = int(item[0]), int(item[1])
                return CounterSample(interface_name, self._rx, self._tx, now)
            raise TypeError(f"unsupported script item: {item!r}")
        if self.read_count > 1:
            self._rx += self.rx_step
            self._tx += self.tx_step
        return CounterSample(interface_name, self._rx, self._tx, now)

    def queue(self, item: object) -> None:
        """Append one scripted value or exception."""
        self._script.append(item)

    def queue_counters(self, pairs: Iterable[tuple[int, int]]) -> None:
        """Append scripted ``(rx, tx)`` pairs."""
        self._script.extend(pairs)

    def reset_read_count(self) -> None:
        """Reset the read counter and simulated counters to their initial values."""
        self.read_count = 0
        self.interfaces_read.clear()
        self._rx = self._initial_rx
        self._tx = self._initial_tx
        self._interface_reads = {name: 0 for name in self._interface_counters}


class FakeNetworkManager:
    """Minimal in-memory implementation of the domain-facing NM contract."""

    def __init__(
        self,
        connections: Sequence[Connection] | None = None,
        default_route_id: int | None = None,
    ) -> None:
        self.connections = list(connections or [])
        self.designated_id: int | None = None
        self.callbacks: list[Callable[[], None]] = []
        self.refresh_count = 0
        self.default_route_id: int | None = default_route_id
        self.link_quality: dict[int, int | None] = {}
        self.availability: dict[int, bool] = {
            connection.id: True
            for connection in self.connections
            if connection.id is not None
        }

    def list_connections(self) -> list[Connection]:
        return list(self.connections)

    def get_connection(self, connection_id: int) -> Connection | None:
        return next((c for c in self.connections if c.id == connection_id), None)

    def designate(self, connection_id: int | None) -> None:
        self.designated_id = connection_id
        self.refresh()

    def watch(self, callback: Callable[[], None]) -> None:
        self.callbacks.append(callback)

    def refresh(self) -> None:
        self.refresh_count += 1
        for callback in list(self.callbacks):
            callback()

    def get_link_quality(self, connection_id: int) -> int | None:
        return self.link_quality.get(connection_id)

    def is_available(self, connection_id: int) -> bool:
        return self.availability.get(connection_id, True)

    def is_default_route(self, connection_id: int) -> bool:
        return self.default_route_id == connection_id

    def mark_unavailable(self, connection_id: int, emit: bool = True) -> None:
        self.availability[connection_id] = False
        if emit:
            self.refresh()

    def mark_available(self, connection_id: int, emit: bool = True) -> None:
        self.availability[connection_id] = True
        if emit:
            self.refresh()

    def set_default_route(self, connection_id: int | None, emit: bool = True) -> None:
        self.default_route_id = connection_id
        if emit:
            self.refresh()

    def add_connection(self, connection: Connection, emit: bool = True) -> None:
        self.connections.append(connection)
        if connection.id is not None:
            self.availability.setdefault(connection.id, True)
        if emit:
            self.refresh()

    def remove_connection(self, connection_id: int, emit: bool = True) -> None:
        self.connections = [c for c in self.connections if c.id != connection_id]
        if emit:
            self.refresh()

    def set_connections(self, connections: Sequence[Connection]) -> None:
        self.connections = list(connections)
        for connection in self.connections:
            if connection.id is not None:
                self.availability.setdefault(connection.id, True)
        self.refresh()

    def emit_change(self) -> None:
        """Simulate a NetworkManager property/signal change."""
        self.refresh()


class FakeNotifier:
    """Collect notifications instead of touching the desktop notification service."""

    def __init__(self) -> None:
        self.notifications: list[dict[str, object]] = []

    def notify(self, title: str, body: str, kind: str = "info", **context: object) -> None:
        self.notifications.append(
            {"title": title, "body": body, "kind": kind, **context}
        )

    def send(self, title: str, body: str, kind: str = "info", **context: object) -> None:
        self.notify(title, body, kind=kind, **context)

    def clear(self) -> None:
        self.notifications.clear()


FIXED_TS = "2026-12-14T16:00:00Z"
FIXED_TS_LATER = "2026-12-14T16:10:00Z"


def make_connection(connection_id: int | None = 1, **overrides: object) -> Connection:
    """Build a valid connection with deterministic timestamps."""
    values: dict[str, object] = {
        "id": connection_id,
        "identity_key": "uuid:11111111-1111-1111-1111-111111111111|ssid:Phone",
        "nm_uuid": "11111111-1111-1111-1111-111111111111",
        "ssid": "Phone",
        "bssid": "AA:BB:CC:DD:EE:FF",
        "interface_name": "wlan0",
        "device_type": "wifi",
        "display_name": "Phone hotspot",
        "first_seen_at_utc": FIXED_TS,
        "last_seen_at_utc": FIXED_TS,
        "created_at_utc": FIXED_TS,
        "updated_at_utc": FIXED_TS,
    }
    values.update(overrides)
    return Connection(**values)


def seed_session_history(
    repository, count: int = 10_000, connection_id: int = 1
) -> list[int]:
    """Bulk-insert deterministic completed sessions and return ids oldest first."""
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(count):
        started = base + timedelta(minutes=index)
        ended = started + timedelta(minutes=10)
        started_iso = format_utc(started)
        ended_iso = format_utc(ended)
        rows.append(
            (
                connection_id,
                started_iso,
                ended_iso,
                600,
                12_000_000,
                2_400_000,
                "completed",
                0,
                started_iso,
                ended_iso,
            )
        )
    repository.connection.executemany(
        """
        INSERT INTO sessions (
            connection_id, started_at_utc, ended_at_utc, duration_seconds,
            rx_bytes, tx_bytes, state, recovery_gap_seconds,
            created_at_utc, updated_at_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    repository.connection.commit()
    return [
        int(row[0])
        for row in repository.connection.execute(
            "SELECT id FROM sessions ORDER BY id"
        ).fetchall()
    ]


def make_session(connection_id: int = 1, **overrides: object):
    """Build a valid session; closed states receive an end timestamp by default."""
    from mobile_data_monitor.domain.models import Session

    values: dict[str, object] = {
        "id": 1,
        "connection_id": connection_id,
        "started_at_utc": FIXED_TS,
        "ended_at_utc": None,
        "duration_seconds": 0,
        "rx_bytes": 0,
        "tx_bytes": 0,
        "state": "active",
        "recovery_gap_seconds": 0,
        "created_at_utc": FIXED_TS,
        "updated_at_utc": FIXED_TS,
    }
    values.update(overrides)
    if values["state"] in {"completed", "recovered"} and values["ended_at_utc"] is None:
        values["ended_at_utc"] = FIXED_TS_LATER
    return Session(**values)


__all__ = [
    "FakeClock",
    "FakeTrafficSource",
    "FakeNetworkManager",
    "FakeNotifier",
    "FIXED_TS",
    "FIXED_TS_LATER",
    "make_connection",
    "make_session",
    "seed_session_history",
]
