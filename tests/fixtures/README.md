# Test fixtures

This directory holds deterministic, offline test data so no test needs a real hotspot, root
access, NetworkManager, or a network connection.

## `networkmanager/*.json`

Recorded snapshots of the NetworkManager values the adapter consumes (device type, interface
name, profile UUID, SSID as text, BSSID, access-point strength, and connection state). They are
plain JSON objects rather than captured D-Bus wire data, which keeps them readable and stable
across NetworkManager versions.

## `counters/*.csv`

Scripted sysfs counter sequences with columns `elapsed_seconds,rx_bytes,tx_bytes`. They cover
steady transfer, a counter reset, a missing interface, permission failure, malformed values, and
a long gap greater than five seconds. Tests drive `FakeTrafficSource` from these sequences instead
of touching `/sys/class/net`.

## Fakes

`fakes.py` provides `FakeClock`, `FakeTrafficSource`, `FakeNetworkManager`, and `FakeNotifier`.
They expose call counters and scripted failures so tests can assert that idle periods cause zero
reads and that failures are surfaced without losing accumulated totals.
