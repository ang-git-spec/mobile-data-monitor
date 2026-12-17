# Privacy and Privilege Audit

This audit records evidence for the privacy, offline, and non-root guarantees of the
project constitution (Principles IV and V) and spec requirements FR-024, FR-034–FR-041,
and FR-061–FR-066.

## Method

Static inspection of `src/` for network clients, telemetry, privilege escalation, and
packet capture; runtime tests that deny outbound sockets during a fake session; storage
permission checks; and a review of where data is written.

## Findings

### No outbound network access or telemetry

```bash
grep -rnE "import (socket|urllib|http|requests|httpx)|from (urllib|http|requests)|sentry|telemetry|analytics|update_check" src/mobile_data_monitor
# (no matches)
```

`tests/integration/test_offline_privacy.py` additionally patches `socket.connect`,
`connect_ex`, `create_connection`, and `getaddrinfo` to raise, then runs a 125-second fake
monitoring session: no socket attempt occurs. There is no update checker, analytics,
crash reporter, or external service client.

### No privileged operations or packet capture

```bash
grep -rnE "sudo|pkexec|setuid|os\.seteuid|subprocess|AF_PACKET|pcap|tcpdump" src/mobile_data_monitor
# (no matches)
```

The app never invokes a shell, never asks for root, never loads a kernel module, and never
captures packets. Traffic comes from the kernel's per-interface sysfs byte counters, and
NetworkManager is accessed read-only over the local system D-Bus (`Gio.DBusProxy`).
Permission errors are surfaced to the user instead of retried with escalation.

### Local-only dependencies

The only OS integrations are local: system D-Bus (NetworkManager), sysfs statistics files,
SQLite, GTK 4, and the desktop notification service. Notifications are `Gio.Notification`
objects delivered to the local daemon through the GTK application; there is no email, SMS,
push, or webhook path.

### Data confinement

All persistent data is confined to the XDG data directory:

```text
$XDG_DATA_HOME/mobile-data-monitor/mobile-data-monitor.sqlite3
# fallback: ~/.local/share/mobile-data-monitor/
```

The directory is created `0700` and the database `0600` (verified by
`tests/integration/test_storage_permissions.py`). CSV exports are written only to the
destination the user explicitly chooses. The Debian `postrm` removes only package-owned
files and preserves the user data directory on remove and purge.

### Stored identifiers

The database stores connection metadata the user can already see locally: display name,
SSID, BSSID, NetworkManager UUID, and interface name. It stores no packet payloads,
addresses, ports, DNS names, browsing data, or device identifiers beyond those connection
fields. Notifications never include payload data.

### No payload inspection

There is no packet capture, no per-application breakdown, and no destination inspection.
Only aggregate per-interface byte counters are read.

## Conclusion

The implementation satisfies the local-only, unprivileged, telemetry-free, and
no-packet-capture requirements. The only network activity is the host traffic being
measured by the kernel counters, which the app reads rather than generates.

## Residual notes

- The GTK/D-Bus stack itself talks to local sockets; the audit's "zero outbound" claim is
  scoped to network sockets, not local Unix/D-Bus sockets required for the desktop session.
- A Debian package installs the desktop entry needed for notifications; running from source
  falls back to the in-app banner.
