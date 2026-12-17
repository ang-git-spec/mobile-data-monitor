"""Read-only NetworkManager D-Bus adapter and connection mapping helpers.

The adapter only reads NetworkManager properties and subscribes to change signals. It never
creates, changes, activates, or deactivates a connection, never shells out to ``nmcli``, and
never requires root. Tests exercise the mapping functions with recorded JSON fixtures and a
fake backend, so no system bus or running NetworkManager is required.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Iterable, Sequence

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

from .repository import (  # noqa: E402
    Repository,
    compute_identity_key,
    normalize_bssid,
    normalize_nm_uuid,
    utc_now_iso,
)

NM_BUS_NAME = "org.freedesktop.NetworkManager"
NM_ROOT_PATH = "/org/freedesktop/NetworkManager"
NM_INTERFACE = "org.freedesktop.NetworkManager"
DEVICE_INTERFACE = "org.freedesktop.NetworkManager.Device"
WIRELESS_INTERFACE = "org.freedesktop.NetworkManager.Device.Wireless"
ACCESS_POINT_INTERFACE = "org.freedesktop.NetworkManager.AccessPoint"
ACTIVE_CONNECTION_INTERFACE = "org.freedesktop.NetworkManager.Connection.Active"

DEFAULT_TIMEOUT_MS = 2000
DEFAULT_RECONCILE_SECONDS = 30

DEVICE_TYPE_ETHERNET = 1
DEVICE_TYPE_WIFI = 2
DEVICE_TYPE_BOND = 10
DEVICE_TYPE_VLAN = 11
DEVICE_TYPE_BRIDGE = 13
DEVICE_TYPE_TUN = 16
DEVICE_TYPE_IP_TUN = 17
DEVICE_TYPE_MACVLAN = 18
DEVICE_TYPE_VXLAN = 19
DEVICE_TYPE_VETH = 20
DEVICE_TYPE_MACSEC = 21
DEVICE_TYPE_DUMMY = 22
DEVICE_TYPE_WIREGUARD = 29
DEVICE_TYPE_LOOPBACK = 32

DEVICE_STATE_ACTIVATED = 100
ACTIVE_STATE_ACTIVATED = 2
_AVAILABLE_DEVICE_STATES = frozenset({40, 50, 60, 70, 80, 90, 100})

WIFI_HOTSPOT_KEYWORDS = (
    "hotspot",
    "phone",
    "iphone",
    "android",
    "pixel",
    "galaxy",
    "mobile",
    "tether",
)

_EXCLUDED_DEVICE_TYPES = frozenset(
    {
        DEVICE_TYPE_ETHERNET,
        DEVICE_TYPE_BOND,
        DEVICE_TYPE_VLAN,
        DEVICE_TYPE_BRIDGE,
        DEVICE_TYPE_TUN,
        DEVICE_TYPE_IP_TUN,
        DEVICE_TYPE_MACVLAN,
        DEVICE_TYPE_VXLAN,
        DEVICE_TYPE_VETH,
        DEVICE_TYPE_MACSEC,
        DEVICE_TYPE_DUMMY,
        DEVICE_TYPE_WIREGUARD,
        DEVICE_TYPE_LOOPBACK,
    }
)

_DEVICE_TYPE_NAMES = {
    DEVICE_TYPE_ETHERNET: "ethernet",
    DEVICE_TYPE_WIFI: "wifi",
}


class NetworkManagerError(RuntimeError):
    """Base class for local NetworkManager adapter failures."""

    kind = "network_manager_error"


class NetworkManagerUnavailable(NetworkManagerError):
    """NetworkManager is not running or its D-Bus service is unreachable."""

    kind = "network_manager_unavailable"


class NetworkManagerPermissionDenied(NetworkManagerError):
    """The system bus refused read access to NetworkManager."""

    kind = "network_manager_permission_denied"


@dataclass(frozen=True)
class ConnectionInfo:
    """Domain-facing snapshot of one NetworkManager connection/device pair."""

    connection_id: int | None
    display_name: str
    device_type: str
    interface_name: str | None
    nm_uuid: str | None = None
    ssid: str | None = None
    bssid: str | None = None
    state: str = "unknown"
    is_default_route: bool = False
    is_hotspot_candidate: bool = False
    link_quality: int | None = None

    def __post_init__(self) -> None:
        if self.device_type not in {"wifi", "ethernet", "other"}:
            raise ValueError("device_type must be wifi, ethernet, or other")
        if self.state not in {"available", "unavailable", "unknown"}:
            raise ValueError("state must be available, unavailable, or unknown")

    @property
    def identity_key(self) -> str:
        """Return the composite identity key for this observation."""
        return compute_identity_key(
            nm_uuid=self.nm_uuid,
            ssid=self.ssid,
            bssid=self.bssid,
            device_type=self.device_type,
            display_name=self.display_name,
            interface_name=self.interface_name,
        )

    @property
    def is_excluded(self) -> bool:
        """Return True when this connection can never be a hotspot candidate."""
        return self.device_type != "wifi"

    @property
    def exclusion_reason(self) -> str | None:
        """Return a user-facing reason for excluding a connection from candidacy."""
        if self.device_type == "wifi":
            return None
        if self.device_type == "ethernet":
            return "wired/home connection — never counted"
        return "VPN, virtual, bridge, bond, or loopback interface — excluded"


@dataclass(frozen=True)
class HotspotSuggestion:
    """An advisory, never auto-selected hotspot suggestion."""

    connection: ConnectionInfo
    reason: str
    unconfirmed: bool = True


def decode_ssid(value: object) -> str | None:
    """Decode an SSID from D-Bus ``ay`` bytes, a byte list, or text."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
    elif isinstance(value, (list, tuple)):
        try:
            raw = bytes(int(item) for item in value)
        except (TypeError, ValueError) as exc:
            raise ValueError("SSID byte array is malformed") from exc
    else:
        raise ValueError(f"unsupported SSID value: {value!r}")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("SSID is not valid UTF-8") from exc


def map_device_type(value: object) -> str:
    """Map a numeric or textual NetworkManager device type to the domain type."""
    if isinstance(value, bool):
        raise ValueError("device type must not be a boolean")
    if isinstance(value, int):
        return _DEVICE_TYPE_NAMES.get(value, "other")
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"wifi", "wireless", "802-11-wireless"}:
            return "wifi"
        if normalized in {"ethernet", "wired", "802-3-ethernet"}:
            return "ethernet"
        if normalized.isdigit():
            return _DEVICE_TYPE_NAMES.get(int(normalized), "other")
        return "other"
    return "other"


def map_device_state(value: object) -> str:
    """Map a NetworkManager device/active-connection state to available/unavailable."""
    if value is None:
        return "unknown"
    if isinstance(value, bool):
        return "unknown"
    if isinstance(value, int):
        # Connecting states (prepare/config/auth/ip-config/ip-check/secondaries)
        # are not disconnections: blocking on them leaves the app stuck on
        # "Paused - hotspot unavailable" while the hotspot is coming up.
        if value in _AVAILABLE_DEVICE_STATES:
            return "available"
        if value in {20, 30, 110, 120}:
            return "unavailable"
        return "unknown"
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"available", "activated", "active", "connected"}:
            return "available"
        if normalized in {
            "unavailable",
            "disconnected",
            "deactivated",
            "failed",
            "down",
        }:
            return "unavailable"
    return "unknown"


def is_excluded_device_type(value: object) -> bool:
    """Return True for wired, VPN, virtual, bridge, bond, and loopback types."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value in _EXCLUDED_DEVICE_TYPES
    normalized = str(value).strip().lower()
    return normalized in {
        "ethernet",
        "wired",
        "vpn",
        "bridge",
        "bond",
        "vlan",
        "virtual",
        "tun",
        "wireguard",
        "loopback",
    }


def is_hotspot_candidate(info: ConnectionInfo) -> bool:
    """Return True only for Wi-Fi connections; suggestions remain unconfirmed."""
    return info.device_type == "wifi"


def connection_info_from_snapshot(
    snapshot: dict[str, object],
    *,
    connection_id: int | None = None,
) -> ConnectionInfo:
    """Map a recorded NetworkManager snapshot into a ``ConnectionInfo``.

    Snapshots are plain JSON objects (see ``tests/fixtures/networkmanager``) so the
    mapping can be verified offline without a system bus.
    """
    record = snapshot.get("connection", snapshot)
    if not isinstance(record, dict):
        raise ValueError("NetworkManager snapshot must contain an object")

    raw_type = record.get("device_type", record.get("type", "other"))
    device_type = map_device_type(raw_type)
    raw_ssid = record.get("ssid")
    ssid = decode_ssid(raw_ssid)
    raw_bssid = record.get("bssid")
    bssid = normalize_bssid(raw_bssid) if raw_bssid else None
    state = map_device_state(record.get("state", "unknown"))
    interface = record.get("interface_name")
    interface_name = str(interface) if interface else None
    display_name = (
        record.get("display_name")
        or record.get("id")
        or ssid
        or interface_name
        or "Connection"
    )
    identifier = record.get("connection_id", connection_id)
    if identifier is not None and not isinstance(identifier, int):
        try:
            identifier = int(identifier)
        except (TypeError, ValueError):
            identifier = None
    link_quality = record.get("link_quality")
    if link_quality is not None:
        try:
            link_quality = int(link_quality)
        except (TypeError, ValueError):
            link_quality = None
        if link_quality is not None and not 0 <= link_quality <= 100:
            link_quality = None
    candidate = record.get("is_hotspot_candidate")
    is_candidate = (
        device_type == "wifi" if candidate is None else bool(candidate)
    ) and device_type == "wifi"
    return ConnectionInfo(
        connection_id=identifier,
        display_name=str(display_name),
        device_type=device_type,
        interface_name=interface_name,
        nm_uuid=normalize_nm_uuid(record.get("nm_uuid")),
        ssid=ssid,
        bssid=bssid,
        state=state,
        is_default_route=bool(record.get("is_default_route", False)),
        is_hotspot_candidate=is_candidate,
        link_quality=link_quality,
    )


def load_snapshot(path: str | Path) -> ConnectionInfo:
    """Load one JSON fixture and return its mapped ``ConnectionInfo``."""
    with Path(path).open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("NetworkManager fixture must contain a JSON object")
    return connection_info_from_snapshot(data)


def hotspot_suggestions(
    connections: Iterable[ConnectionInfo],
) -> list[HotspotSuggestion]:
    """Return advisory Wi-Fi suggestions; no connection is ever auto-selected."""
    suggestions: list[HotspotSuggestion] = []
    for connection in connections:
        if not is_hotspot_candidate(connection):
            continue
        label = f"{connection.ssid or ''} {connection.display_name}".lower()
        if any(keyword in label for keyword in WIFI_HOTSPOT_KEYWORDS):
            reason = "Name looks like a phone hotspot; still unconfirmed."
        else:
            reason = "Wi-Fi network; suggested only, never selected automatically."
        suggestions.append(
            HotspotSuggestion(connection=connection, reason=reason, unconfirmed=True)
        )
    return suggestions


def _as_property(proxy: Gio.DBusProxy, name: str) -> object:
    variant = proxy.get_cached_property(name)
    return variant.unpack() if variant is not None else None


def _call(
    bus: Gio.DBusConnection,
    path: str,
    interface: str,
    method: str,
    parameters: GLib.Variant | None,
    reply_type: GLib.VariantType | None,
    timeout_ms: int,
) -> object:
    reply = bus.call_sync(
        NM_BUS_NAME,
        path,
        interface,
        method,
        parameters,
        reply_type,
        Gio.DBusCallFlags.NONE,
        timeout_ms,
        None,
    )
    return reply.unpack()


class NetworkManagerAdapter:
    """Read-only NetworkManager adapter implementing the domain-facing contract."""

    def __init__(
        self,
        repository: Repository | None = None,
        *,
        bus: Gio.DBusConnection | None = None,
        snapshots: Sequence[dict[str, object]] | None = None,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
    ) -> None:
        self.repository = repository
        self.bus = bus
        self.timeout_ms = timeout_ms
        self._snapshots = list(snapshots) if snapshots is not None else None
        self._connections: list[ConnectionInfo] = []
        self._callbacks: list[Callable[[], None]] = []
        self._subscriptions: list[int] = []
        self._reconcile_source = 0
        self._last_error: str | None = None
        self._primary_path: str | None = None
        self.show_all_interfaces = False

    # -- contract ------------------------------------------------------

    @property
    def last_error(self) -> str | None:
        """Return the last adapter failure kind, or None."""
        return self._last_error

    @property
    def is_available(self) -> bool:
        """Return True when the last refresh succeeded."""
        return self._last_error is None

    def list_connections(self) -> list[ConnectionInfo]:
        """Return the cached ordered connection snapshot."""
        return list(self._connections)

    def set_show_all_interfaces(self, enabled: bool) -> None:
        """Expose non-Wi-Fi interfaces as explicit choices in the advanced mode.

        This never changes what is counted: a session still measures only the one
        explicitly designated interface, and hotspot suggestions stay Wi-Fi-only.
        """
        self.show_all_interfaces = bool(enabled)

    def get_connection(self, connection_id: int) -> ConnectionInfo | None:
        """Return one connection by stable local identifier."""
        return next(
            (
                item
                for item in self._connections
                if item.connection_id == connection_id
            ),
            None,
        )

    def watch(self, callback: Callable[[], None]) -> None:
        """Register a callback invoked after the cached snapshot changes."""
        self._callbacks.append(callback)

    def refresh(self) -> list[ConnectionInfo]:
        """Re-read NetworkManager (or the configured fixture) and notify watchers."""
        try:
            if self._snapshots is not None:
                connections = [
                    connection_info_from_snapshot(snapshot)
                    for snapshot in self._snapshots
                ]
            else:
                connections = self._read_system_bus()
            self._connections = self._persist_metadata(connections)
            self._last_error = None
        except NetworkManagerPermissionDenied as exc:
            self._last_error = exc.kind
            self._connections = []
        except (NetworkManagerError, GLib.Error, OSError, ValueError) as exc:
            self._last_error = (
                exc.kind if isinstance(exc, NetworkManagerError) else "network_manager_unavailable"
            )
            self._connections = []
        return self.list_connections()

    def get_link_quality(self, connection_id: int) -> int | None:
        """Return Wi-Fi signal strength for a connection, when reported."""
        info = self.get_connection(connection_id)
        return info.link_quality if info else None

    def is_default_route(self, connection_id: int) -> bool:
        """Return True when NetworkManager marks the connection as the default route."""
        info = self.get_connection(connection_id)
        return bool(info and info.is_default_route)

    # -- reconciliation and signals -----------------------------------

    def start_reconciliation(self, interval_seconds: int = DEFAULT_RECONCILE_SECONDS) -> None:
        """Start the low-frequency session-only reconciliation fallback."""
        if self._reconcile_source:
            return
        self._reconcile_source = GLib.timeout_add_seconds(
            max(1, int(interval_seconds)), self._reconcile_tick
        )

    def stop_reconciliation(self) -> None:
        """Stop the reconciliation fallback so idle windows do no background work."""
        if self._reconcile_source:
            GLib.source_remove(self._reconcile_source)
            self._reconcile_source = 0

    def _reconcile_tick(self) -> bool:
        self.refresh()
        return GLib.SOURCE_CONTINUE

    def _notify_watchers(self) -> None:
        for callback in list(self._callbacks):
            try:
                callback()
            except Exception:  # pragma: no cover - callback boundary
                continue

    def _ensure_subscriptions(self) -> None:
        if self._subscriptions or self.bus is None:
            return
        signals = (
            (NM_BUS_NAME, "DeviceAdded"),
            (NM_BUS_NAME, "DeviceRemoved"),
            (DEVICE_INTERFACE, "StateChanged"),
            (DEVICE_INTERFACE, "PropertiesChanged"),
        )
        for interface, member in signals:
            subscription = self.bus.signal_subscribe(
                None,
                interface,
                member,
                None,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_bus_signal,
            )
            self._subscriptions.append(subscription)

    def _on_bus_signal(
        self,
        _connection: Gio.DBusConnection,
        _sender_name: str,
        _object_path: str,
        _interface_name: str,
        _signal_name: str,
        _parameters: GLib.Variant,
    ) -> None:
        GLib.idle_add(self._signal_refresh)

    def _signal_refresh(self) -> bool:
        self.refresh()
        self._notify_watchers()
        return GLib.SOURCE_REMOVE

    # -- internals -----------------------------------------------------

    def _persist_metadata(
        self, connections: Sequence[ConnectionInfo]
    ) -> list[ConnectionInfo]:
        if self.repository is None:
            return list(connections)
        stored: list[ConnectionInfo] = []
        timestamp = utc_now_iso()
        for info in connections:
            try:
                record = self.repository.record_connection_observation(
                    nm_uuid=info.nm_uuid,
                    ssid=info.ssid,
                    bssid=info.bssid,
                    interface_name=info.interface_name,
                    device_type=info.device_type,
                    display_name=info.display_name,
                    observed_at_utc=timestamp,
                )
            except Exception:
                stored.append(info)
                continue
            stored.append(replace(info, connection_id=record.id))
        return stored

    def _get_bus(self) -> Gio.DBusConnection:
        if self.bus is None:
            try:
                self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            except GLib.Error as exc:
                raise NetworkManagerUnavailable(str(exc)) from exc
        return self.bus

    def _proxy(self, path: str, interface: str) -> Gio.DBusProxy:
        try:
            return Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SYSTEM,
                Gio.DBusProxyFlags.NONE,
                None,
                NM_BUS_NAME,
                path,
                interface,
                None,
            )
        except GLib.Error as exc:
            message = str(exc)
            if "AccessDenied" in message or "not allowed" in message.lower():
                raise NetworkManagerPermissionDenied(message) from exc
            raise NetworkManagerUnavailable(message) from exc

    def _read_system_bus(self) -> list[ConnectionInfo]:
        bus = self._get_bus()
        root = self._proxy(NM_ROOT_PATH, NM_INTERFACE)
        devices = _as_property(root, "Devices")
        if devices is None:
            devices = _call(
                bus,
                NM_ROOT_PATH,
                NM_INTERFACE,
                "GetDevices",
                None,
                GLib.VariantType.new("(ao)"),
                self.timeout_ms,
            )
            devices = devices[0] if isinstance(devices, tuple) else devices
        primary = _as_property(root, "PrimaryConnection")
        self._primary_path = str(primary) if primary else None
        self._ensure_subscriptions()

        connections: list[ConnectionInfo] = []
        for device_path in devices or []:
            info = self._read_device(bus, str(device_path))
            if info is not None:
                connections.append(info)
        connections.sort(
            key=lambda item: (
                item.display_name.casefold(),
                item.interface_name or "",
            )
        )
        return connections

    def _read_device(
        self, bus: Gio.DBusConnection, device_path: str
    ) -> ConnectionInfo | None:
        device = self._proxy(device_path, DEVICE_INTERFACE)
        interface_name = _as_property(device, "Interface")
        raw_type = _as_property(device, "DeviceType")
        device_type = map_device_type(raw_type)
        state = map_device_state(_as_property(device, "State"))
        active_path = _as_property(device, "ActiveConnection")
        active_path_text = str(active_path) if active_path else None

        nm_uuid = None
        display_name = None
        active_state = None
        is_default = False
        if active_path_text:
            try:
                active = self._proxy(active_path_text, ACTIVE_CONNECTION_INTERFACE)
            except NetworkManagerError:
                active = None
            if active is not None:
                nm_uuid = _as_property(active, "Uuid")
                display_name = _as_property(active, "Id")
                active_state = _as_property(active, "State")
                is_default = bool(_as_property(active, "Default"))
        if active_path_text and active_path_text == self._primary_path:
            is_default = True
        if active_state == ACTIVE_STATE_ACTIVATED:
            state = "available"

        ssid = None
        bssid = None
        link_quality = None
        if device_type == "wifi":
            try:
                wireless = self._proxy(device_path, WIRELESS_INTERFACE)
                ap_path = _as_property(wireless, "ActiveAccessPoint")
                if ap_path:
                    access_point = self._proxy(str(ap_path), ACCESS_POINT_INTERFACE)
                    ssid = decode_ssid(_as_property(access_point, "Ssid"))
                    bssid = normalize_bssid(_as_property(access_point, "HwAddress"))
                    link_quality = _as_property(access_point, "Strength")
                    if link_quality is not None:
                        try:
                            link_quality = int(link_quality)
                        except (TypeError, ValueError):
                            link_quality = None
                        if link_quality is not None and not 0 <= link_quality <= 100:
                            link_quality = None
            except (NetworkManagerError, GLib.Error, ValueError):
                pass

        interface_text = str(interface_name) if interface_name else None
        label = str(display_name) if display_name else (ssid or interface_text or "Connection")
        try:
            identity_key = compute_identity_key(
                nm_uuid=nm_uuid,
                ssid=ssid,
                bssid=bssid,
                device_type=device_type,
                display_name=label,
                interface_name=interface_text,
            )
        except ValueError:
            return None
        del identity_key

        return ConnectionInfo(
            connection_id=None,
            display_name=label,
            device_type=device_type,
            interface_name=interface_text,
            nm_uuid=normalize_nm_uuid(nm_uuid),
            ssid=ssid,
            bssid=bssid,
            state=state,
            is_default_route=is_default,
            is_hotspot_candidate=device_type == "wifi",
            link_quality=link_quality,
        )


__all__ = [
    "NM_BUS_NAME",
    "NM_ROOT_PATH",
    "NM_INTERFACE",
    "DEVICE_INTERFACE",
    "WIRELESS_INTERFACE",
    "ACCESS_POINT_INTERFACE",
    "ACTIVE_CONNECTION_INTERFACE",
    "DEFAULT_TIMEOUT_MS",
    "DEFAULT_RECONCILE_SECONDS",
    "NetworkManagerError",
    "NetworkManagerUnavailable",
    "NetworkManagerPermissionDenied",
    "ConnectionInfo",
    "HotspotSuggestion",
    "decode_ssid",
    "map_device_type",
    "map_device_state",
    "is_excluded_device_type",
    "is_hotspot_candidate",
    "connection_info_from_snapshot",
    "load_snapshot",
    "hotspot_suggestions",
    "NetworkManagerAdapter",
]
