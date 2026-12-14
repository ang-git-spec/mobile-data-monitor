# Contract: NetworkManager D-Bus Backend

**Feature**: `specs/001-mobile-data-usage-monitor`
**Type**: Consumed system interface
**Provider**: NetworkManager on the local system bus
**Consumer**: `services/network_manager.py`

## Purpose

Discover network connections, identify the user-designated phone hotspot, observe connection
state changes, and supply the interface name used for kernel traffic counters. The app never
modifies NetworkManager configuration and never needs root privileges.

## Transport

- D-Bus system bus: `org.freedesktop.NetworkManager`
- Root object: `/org/freedesktop/NetworkManager`
- Client: `Gio.DBusProxy` / asynchronous `Gio.DBusConnection.call` with a 2-second timeout
- No shelling out to `nmcli`, no private NetworkManager libraries, no D-Bus helper process

## Consumed interfaces and members

| Interface | Member | Use |
|-----------|--------|-----|
| `org.freedesktop.NetworkManager` | `GetDevices()` / property `Devices` | Enumerate managed devices |
| `org.freedesktop.NetworkManager` | signal `DeviceAdded(o)` | Refresh device list |
| `org.freedesktop.NetworkManager` | signal `DeviceRemoved(o)` | Mark device unavailable |
| `org.freedesktop.NetworkManager` | property `PrimaryConnection` | Detect default-route changes |
| `org.freedesktop.NetworkManager.Device` | `Interface` | Kernel interface name for sysfs counters |
| `org.freedesktop.NetworkManager.Device` | `DeviceType` | Classify Wi-Fi, Ethernet, virtual/other |
| `org.freedesktop.NetworkManager.Device` | `State` | Detect unavailable/activated states |
| `org.freedesktop.NetworkManager.Device` | `ActiveConnection` | Resolve the active profile |
| `org.freedesktop.NetworkManager.Device` | signal `StateChanged(u,u,u)` | React to link changes |
| `org.freedesktop.NetworkManager.Device` | signal `PropertiesChanged` | Refresh cached metadata |
| `org.freedesktop.NetworkManager.Device.Wireless` | `ActiveAccessPoint`, `GetAccessPoints()` | Resolve SSID/BSSID and signal strength |
| `org.freedesktop.NetworkManager.AccessPoint` | `Ssid` (`ay`), `HwAddress`, `Strength` | Hotspot identity and link-quality context |
| `org.freedesktop.NetworkManager.Connection.Active` | `Id`, `Uuid`, `Type`, `Devices`, `Default`, `State` | Profile identity and default-route state |
| `org.freedesktop.NetworkManager.IP4Config` | `Gateway`, `AddressData` | Display context only; never used for counting |

Property names and types follow the public NetworkManager D-Bus API. Optional properties that
are absent on older versions MUST be treated as unavailable, not as an error.

## Domain-facing backend contract

The UI, sampler, and recovery service depend on a small internal protocol, not on raw D-Bus
objects:

| Operation | Result |
|-----------|--------|
| `list_connections()` | Ordered list of `ConnectionInfo` records |
| `get_connection(connection_id)` | One `ConnectionInfo` or `None` |
| `watch(callback)` | Register a callback for connection-state changes |
| `refresh()` | Re-read the current NetworkManager snapshot |
| `get_link_quality(connection_id)` | Integer 0–100 or `None` |
| `is_default_route(connection_id)` | Boolean used only for UI warnings |

`ConnectionInfo` contains:

- `connection_id` (stable local database identifier when known)
- `display_name`
- `device_type` (`wifi`, `ethernet`, `other`)
- `interface_name`
- `nm_uuid`
- `ssid` (nullable)
- `bssid` (nullable)
- `state` (`available`, `unavailable`, `unknown`)
- `is_default_route`
- `is_hotspot_candidate` (advisory suggestion only)

## Identity rules

The backend MUST expose enough data for the repository to compute a composite `identity_key`.
Normalize `nm_uuid` to lowercase, keep `ssid` as the exact decoded UTF-8 string without case
folding, normalize `bssid` to uppercase colon-separated hex, and percent-encode `%`, `|`, and `:`
inside `ssid` and `display_name`. Compose the key in this order:

1. `uuid:<nm_uuid>|ssid:<ssid>` when both are present.
2. `ssid:<ssid>|bssid:<bssid>` when the UUID is absent and both SSID and BSSID are present.
3. `uuid:<nm_uuid>|type:<device_type>` for wired/other connections when the UUID is present and
   the SSID is absent.
4. `type:<device_type>|name:<display_name>` when no UUID, SSID, or BSSID is available; this key
   is provisional and MUST require explicit user confirmation before counting.

Omit null components; never substitute empty strings. Percent-encode `%`, `|`, and `:` in SSID and display-name components. Multiple matches, provisional-key collisions, missing SSID/BSSID, or
any ambiguity MUST require explicit user confirmation and MUST NOT be merged automatically. The
backend MUST NOT auto-select a connection, and MUST NOT use interface name alone as identity.

## Hotspot suggestion rules

- Only `device_type = wifi` connections are hotspot candidates.
- Ethernet connections are always labeled as wired/home and are never auto-selected.
- Advisory suggestions may use SSID keywords and local names; they are marked unconfirmed.
- Virtual, VPN, bridge, bond, and loopback devices are not hotspot candidates. They may be shown
  only behind an advanced "show all interfaces" option with a warning.

## Failure modes

| Condition | Required behavior |
|-----------|-------------------|
| NetworkManager not running | Show an actionable banner; disable Start; monitoring cannot begin |
| D-Bus permission denied | Show an actionable banner; do not fall back to `nmcli` or root |
| Signal missed or stale | Reconcile on a low-frequency timer and on window focus; never trust stale state for sampling |
| Active device disappears | Emit an unavailable event within 2 seconds; sampler pauses |
| Same hotspot returns | Emit an available event with matching identity; sampler may resume automatically |
| Different connection appears | Emit an available event; sampler remains paused until user confirmation |
| Multiple APs match the SSID | Use BSSID; if still ambiguous, require user confirmation |
| Property missing on older NM | Treat as unknown; keep the connection usable if interface and type are known |

## Permissions and privacy

- Read-only access to NetworkManager properties and signals.
- No connection creation, modification, activation, or deactivation.
- No carrier, internet, or external API access.
- SSID/BSSID and interface names remain local to the SQLite database.

## Test double contract

Automated tests replace the D-Bus backend with an in-memory fake that:

- returns configured `ConnectionInfo` lists,
- can emit available/unavailable and default-route changes,
- can simulate missing SSID/BSSID and ambiguous matches,
- records callback invocations,
- never touches the system bus.

Contract tests MUST verify that the real adapter maps D-Bus property types correctly using
recorded fixtures, without requiring a running NetworkManager.
