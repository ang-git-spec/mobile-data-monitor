# Contract: Linux Kernel Traffic Counters

**Feature**: `specs/001-mobile-data-usage-monitor`
**Type**: Consumed operating-system interface
**Provider**: Linux kernel via sysfs
**Consumer**: `services/traffic_source.py`

## Purpose

Provide the raw byte counters for the designated hotspot interface without root, packet capture,
or external tools. The counters represent all host traffic on that network interface.

## Paths and units

For an interface name `IFACE` supplied by NetworkManager:

| Path | Meaning | Unit |
|------|---------|------|
| `/sys/class/net/IFACE/statistics/rx_bytes` | Bytes received by the host on this interface | unsigned 64-bit decimal |
| `/sys/class/net/IFACE/statistics/tx_bytes` | Bytes transmitted by the host on this interface | unsigned 64-bit decimal |

Values are cumulative since the interface was created or its counters were last reset. They
include all protocols and payloads, including VPN-encapsulated traffic on the physical
interface. They do not include traffic from other devices connected to the same phone hotspot.

## Access and cadence

- Read permission is normally world-readable; no root or capabilities are required.
- Read exactly once per second while a session is active, and once at session start and stop.
- Do not read while idle.
- Open, read, and close each file per sample; this is two tiny reads per second and avoids
  holding descriptors across interface renames.
- The interface name MUST come from the active NetworkManager device, not from a hard-coded
  name such as `wlan0`.

## Sampling vs persistence

- The 1-second read drives live display and rolling windows only; it is never written to SQLite.
- A 60-second usage sample is persisted transactionally for statistics and baseline evidence.
- A 30-second checkpoint is persisted transactionally for recovery and includes cumulative totals
  and the last sample timestamp.
- Recovery loss is bounded by the 30-second checkpoint interval, which is within the current
  uncommitted 60-second sample. "Sample" in the persistence guarantee means the 60-second usage
  sample, not the 1-second live tick.

## Sample result

`read_counters(interface_name)` returns either:

- `CounterSample(interface_name, rx_bytes, tx_bytes, read_at_monotonic)`, or
- a typed failure: `interface_missing`, `permission_denied`, `malformed_value`, `io_error`.

## Counter continuity rules

| Condition | Required behavior |
|-----------|-------------------|
| New value ≥ previous value | Add the difference to the session totals |
| New value < previous value | Treat as reset/wrap; add nothing for that sample, reset the local baseline, record a `counter_reset` gap |
| Interface file missing | Treat the connection as unavailable; pause counting; notify; keep session open |
| Permission denied | Pause counting and show an actionable error; never retry with elevated privileges |
| Malformed or empty value | Skip the sample, log locally without payload data, and keep the previous totals |
| Sample interval > 5 seconds | Treat as a discontinuity; reset rate windows and record a `suspend` gap; do not fabricate bytes |

## Speed derivation

- Bytes are converted to bits, then to decimal Mbps: `delta_bytes * 8 / elapsed_seconds / 1e6`.
- Use the actual elapsed time between counter reads, not an assumed one second.
- A direction with zero bytes reports `0.0 Mbps`.
- A reset sample reports `0.0 Mbps` for that interval and does not lower cumulative totals.
- Display uses a 3-sample rolling average; baseline/drop evaluation uses a 60-sample rolling
  average.

## Privacy and scope

- Only byte counts are read. No packet contents, addresses, ports, or DNS names are inspected.
- Only the designated interface is read. Counters from other interfaces are never summed.
- The measured scope is the Ubuntu host's own traffic; other hotspot clients are out of scope.

## Failure handling

- Failures are surfaced in the UI as a connection/measurement warning, with the session kept
  open and the last valid totals preserved.
- Repeated failures MUST NOT produce a log line every second; rate-limit diagnostics.
- The sampler MUST NOT busy-loop on a missing file; it waits for the next one-second tick or a
  NetworkManager availability event.

## Test double contract

Automated tests inject a fake traffic source that:

- returns scripted counter sequences,
- simulates resets, missing files, permission errors, malformed values, and long gaps,
- exposes the read call count so tests can assert one read per active second and zero reads
  while idle,
- never accesses the real filesystem.
