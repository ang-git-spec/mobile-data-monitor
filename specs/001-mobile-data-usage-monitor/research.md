# Phase 0 Research: Mobile Data Monitor

**Feature**: `specs/001-mobile-data-usage-monitor`
**Date**: 2026-12-14
**Status**: Complete — all technical unknowns resolved

## 1. Runtime and UI stack

**Decision**: A single-process Python 3 application using GTK 4 through PyGObject
(`gi.repository.Gtk`, `GLib`, `Gio`). No libadwaita, no Electron, no Node.js, no web server.
The UI is built with native GTK widgets and a small project CSS file that forces a dark,
minimal theme.

**Rationale**: GTK 4 and PyGObject are the requested stack and are available as Ubuntu system
packages. A single GLib main loop avoids a second event loop, threading model, or bundled
runtime. GTK 4 already provides a dark Adwaita theme, header bars, list/column views, file
dialogs, and notifications, so libadwaita is not required to meet the interface requirement.
Avoiding libadwaita removes one version-sensitive dependency and keeps the install smaller.

**Alternatives considered**:
- **libadwaita**: nicer adaptive widgets, but an extra system package with different versions
  across Ubuntu 22.04 and 24.04. Deferred; can be adopted later if the plain GTK UI proves
  insufficient.
- **Electron / Tauri / web UI**: explicitly excluded and would violate the native, low-resource,
  minimal-dependency principles.
- **Qt / PySide**: also native and capable, but GTK 4 is the requested Ubuntu-native stack and
  is already present on the target desktop.

## 2. Connection discovery and identity

**Decision**: Use NetworkManager's D-Bus API through `Gio.DBusProxy` and asynchronous Gio calls.
The bus name is `org.freedesktop.NetworkManager`; the root object exposes
`GetDevices()`/`GetAllDevices()`, and device, wireless, access-point, active-connection, and
IP-config objects expose the standard NetworkManager properties. Subscribe to
`DeviceAdded`, `DeviceRemoved`, device `PropertiesChanged`, and active-connection
`StateChanged` signals. Cache a small connection snapshot and refresh it on signals, with a
low-frequency reconciliation only if a signal is missed.

**Rationale**: `Gio.DBusProxy` is part of PyGObject, so no `python-dbus`, `pydbus`, or external
service is added. NetworkManager is the standard Ubuntu network manager and already knows which
Wi-Fi access point and connection profile are active. Reading properties does not require root
for a normal desktop user; privileged operations such as changing connections are never needed.
Asynchronous calls keep the UI responsive.

**Hotspot identity**: Store and compare the NetworkManager connection UUID, SSID, and access-point
BSSID. Interface name is metadata only and never part of the identity. Match in this order:
1. Same connection UUID and SSID.
2. Same SSID and BSSID when the UUID changed.
3. A provisional type+name key only when no UUID, SSID, or BSSID is available, always with
   explicit confirmation.
4. If multiple or no candidates match, require explicit user confirmation.

Normalize UUIDs to lowercase, keep SSIDs as exact UTF-8, percent-encode delimiters, uppercase
colon-separated BSSIDs, and omit null components. The BSSID is the phone's hotspot Wi-Fi MAC
address and is normally stable across reconnects; the SSID alone is not unique. Interface names
are not stable identities and are never used alone. A composite `identity_key` is stored so
reconnects can be recognized without confusing home and phone networks.

**Alternatives considered**:
- **`nmcli` subprocess**: requires parsing human-oriented output and spawns processes; rejected.
- **Raw netlink / ethtool**: lower-level, more code, and still needs NetworkManager for
  connection-profile identity; rejected for v1.
- **SSID-only matching**: collides when two networks share a name; rejected.
- **BSSID-only matching**: breaks if the phone randomizes or changes its hotspot MAC; rejected
  as the sole key.
- **Automatic hotspot selection by name heuristics**: unsafe and explicitly rejected by the
  clarification; heuristics may only produce advisory suggestions.

## 3. Distinguishing the phone hotspot from home fiber

**Decision**: List managed connections with type and name. Wi-Fi connections are the only
hotspot candidates; Ethernet is shown as a fiber/home connection and is never selected
automatically. The user must explicitly designate the monitored hotspot. Advisory suggestions
may mark Wi-Fi networks whose SSID contains common tethering terms (for example "hotspot",
"iPhone", "Android", "Galaxy", "Pixel", "Redmi", "Moto"), but suggestions are labeled
unconfirmed and never start counting.

**Rationale**: The app cannot reliably inspect the phone or prove that an AP is a tether. Home
Wi-Fi and a phone hotspot can both look like ordinary Wi-Fi. Explicit designation is the only
safe rule and was the clarified product decision. Name heuristics are cheap, local, and
optional; they reduce clicks without creating false confidence.

**Alternatives considered**:
- **Gateway MAC/OUI database**: would require a bundled vendor database or external lookup;
  adds size/maintenance and can be wrong with MAC randomization.
- **Treat all Wi-Fi as hotspot**: would count home Wi-Fi usage; rejected.
- **Require the user to disable fiber first**: unnecessary and hostile; explicit selection is
  sufficient.
- **Inspect DHCP option 114 / captive portal**: unreliable and privacy-invasive; rejected.

## 4. Traffic counters

**Decision**: Read the Linux per-interface counters from
`/sys/class/net/<interface>/statistics/rx_bytes` and `tx_bytes` once per second. The interface
name comes from the designated NetworkManager device's `Interface` property. Reads are
unprivileged, require no packet capture, and use only the standard library. Counters are
treated as unsigned 64-bit monotonic values.

**Rationale**: The kernel already maintains exact byte counts for the host's traffic on each
interface. Reading two small sysfs files per second is far cheaper than packet capture and
cannot see payloads, supporting privacy and low CPU. It correctly counts all host traffic on
the hotspot interface, including VPN-encapsulated traffic, without double-counting the VPN
interface.

**Reset and error handling**: If a new counter value is lower than the previous one (interface
down/up, driver reload, wrap, or reboot), no usage is added for that sample; the baseline is
reset to the new value and the event is recorded. If the files disappear, the connection is
treated as unavailable and counting pauses. A sample interval greater than five seconds is a
discontinuity (suspend/resume or missed timer); the rate windows are reset and a gap is
recorded rather than fabricating traffic.

**Alternatives considered**:
- **`/proc/net/dev`**: equivalent but requires parsing a multi-interface table; sysfs is more
  direct.
- **libpcap / nethogs / iftop**: packet capture is heavier, often needs elevated privileges,
  and sees more data than necessary; rejected.
- **NetworkManager statistics**: not exposed as a stable byte-counter API; rejected.
- **`vnstat` / external daemon**: external dependency and daemon; rejected.

## 5. Sampling and speed calculations

**Decision**: Use one `GLib.timeout_add` timer at 1000 ms while a session is active. Each tick:
read the two counters, compute deltas over the actual elapsed time using
`CLOCK_BOOTTIME` (falling back to `time.monotonic()`), and maintain:
- a 3-sample rolling window for displayed download/upload speed (about 3 seconds),
- a 60-sample rolling window for baseline and drop evaluation (about 60 seconds).

When the session is idle or stopped, no sampling timer runs. UI updates happen in the same
callback. Database checkpoints are written at most every 30 seconds and 60-second samples at
most once per minute.

**Rationale**: A single timer in the GTK main loop avoids threads, locks, and cross-thread UI
updates. One-second granularity is enough for live Mbps and satisfies the one-second refresh
requirement. The short window keeps the display responsive; the long window prevents a single
noisy second from being treated as a sustained drop. `CLOCK_BOOTTIME` includes suspend time,
so session duration matches wall-clock elapsed time across sleep while remaining immune to
manual clock changes.

**Alternatives considered**:
- **100 ms sampling**: more CPU and UI churn without a user-visible benefit.
- **1-second instantaneous speed only**: too noisy for drop detection.
- **30-second display average**: sluggish and unhelpful for live use.
- **Background thread/asyncio**: unnecessary at 1 Hz and adds synchronization complexity.
- **`time.time()` for duration**: susceptible to clock changes; rejected.

## 6. Baseline and speed-drop detection

**Decision**:
- Establish a per-connection, per-direction baseline after at least 10 minutes of active
  transfer. The baseline is the median of the 60-second rolling averages collected during
  warm-up (one value per minute), which is robust to short spikes.
- While no suspected drop is active, update the baseline upward only when 10 consecutive
  60-second averages are at least 120% of the current baseline; use their median. Never lower
  the baseline automatically during monitoring. The user can recalibrate at any time.
- Evaluate a drop when the 60-second rolling average in a direction is at or below 50% of that
  direction's baseline for at least 120 continuous seconds.
- "Continuous active transfer" means the direction's byte counter increased in at least 90% of
  the one-second samples in the evaluation window. This prevents idle or sparse traffic from
  being treated as a drop while still detecting severe throttling that transfers only a few
  kilobytes per second.
- Freeze baseline updates while a suspected drop is active. Record the start, observed speeds,
  baseline, cumulative cycle usage, and Wi-Fi signal strength (NetworkManager AP `Strength`)
  when available.
- Require recovery before a new event for the same ongoing degradation; label every event
  "suspected throttling".

**Rationale**: A median warm-up resists startup noise. Upward-only adaptation avoids the
failure where a long throttled period gradually becomes the "normal" baseline. The 50%/2-minute
defaults come from the clarified specification. Requiring real traffic prevents the most common
false positive: an idle link has zero speed but is not throttled. Signal strength is recorded as
context, not as proof, because the app cannot distinguish carrier throttling from local Wi-Fi
interference.

**Alternatives considered**:
- **Continuous EWMA of all samples**: would drift downward during throttling and stop detecting
  it; rejected.
- **Fixed baseline from first minute**: too sensitive to a slow start; rejected.
- **Downward auto-adaptation**: makes throttling invisible over time; rejected.
- **Trigger on any 60-second drop regardless of traffic**: produces false positives at idle;
  rejected.
- **Multiple time-of-day baselines**: useful but adds state and warm-up complexity; deferred.

## 7. FUP correlation

**Decision**: Store the cumulative usage at the start of every suspected drop event. In the
correlation view, show each event and, once at least three events exist, present the observed
minimum-to-maximum usage range, the median, the sample count, and the link-quality context.
Label the result "observed estimate, not a confirmed carrier limit". With fewer than three
events, show "insufficient data".

**Rationale**: The app cannot know the carrier's policy; it can only present the usage levels
where speed fell. A min–max range plus median is transparent, requires no statistical library,
and avoids implying false precision. At least three events is the clarified minimum.

**Alternatives considered**:
- **Fit a statistical model**: overkill for a handful of observations and implies confidence
  the data does not support.
- **Require the user to enter a threshold**: contradicts the requirement that the limit is
  unknown.
- **Single "estimated limit" number**: misleading; a range is more honest.

## 8. Persistence, migrations, and data volume

**Decision**: Use Python's standard-library `sqlite3` with:
- WAL journal mode, `foreign_keys=ON`, `busy_timeout=5000`, `synchronous=NORMAL`;
- a versioned schema tracked with `PRAGMA user_version`;
- forward-only migrations applied in a transaction at startup;
- one connection owned by the main thread, with short transactions;
- a database at `$XDG_DATA_HOME/mobile-data-monitor/mobile-data-monitor.sqlite3`
  (`~/.local/share/...` fallback), directory mode `0700`, file mode `0600`.

Write a 60-second `usage_samples` row for statistics and baseline history, and a one-row
`session_checkpoints` record every 30 seconds for crash recovery. Do not write per-second rows.

**Rationale**: SQLite is mandated by the constitution, is in the Python standard library, and
needs no server. WAL keeps reads responsive while writing. 60-second samples are enough for
day/week/month attribution and baseline evidence; a 30-second checkpoint meets the 30-second
recovery-loss target. One year of continuous monitoring produces about 525,000 sample rows,
which SQLite handles comfortably on a desktop; the 30-second checkpoint is a single row per
active session, so it adds no meaningful volume.

**Alternatives considered**:
- **ORM (SQLAlchemy)**: extra runtime dependency and abstraction for a small schema; rejected.
- **JSON/CSV files**: poor concurrency, migrations, and aggregation; rejected.
- **External database**: violates the constitution and adds a service; rejected.
- **No sample rows, session totals only**: cannot split sessions across day/week/month
  boundaries or reconstruct baseline evidence; rejected.
- **Per-second rows**: excessive volume and writes for the chosen statistics; rejected.

## 9. Recovery after reboot or unexpected exit

**Decision**: A session row is created with state `active` at start. The last 30-second
checkpoint holds cumulative bytes, accumulated duration, and the last sample time. On startup,
any `active` session is marked `interrupted` and the UI offers Resume or Finalize.
- **Resume**: record a `recovery` gap from the checkpoint time to now, do not add that gap to
  session duration or usage, and continue the same session. Re-baseline the raw counters to
  the current sysfs values so traffic during downtime is never attributed.
- **Finalize**: end the session at the checkpoint time, keep its totals, and mark it
  `recovered`.

**Rationale**: One row per active session is sufficient for crash recovery and avoids a
write-amplification problem. Ignoring the counter difference across downtime prevents counting
unobserved traffic. A recovery gap row makes the missing period visible and satisfies the
clarified duration rule.

**Alternatives considered**:
- **Automatic resume without asking**: risks silently attributing downtime or starting on a
  different connection; rejected.
- **Discard interrupted sessions**: loses the user's data; rejected.
- **Write per-second checkpoints**: increases disk writes by 30× with no requirement; rejected.

## 10. Statistics, filtering, and time zones

**Decision**: Store all timestamps as UTC ISO 8601 strings. Store per-sample byte deltas.
Compute day and month buckets in SQL with SQLite's `localtime` modifier, then aggregate daily
rows into ISO weeks in Python using `date.isocalendar()` (weeks start Monday). Display
timestamps with the system local time zone using `zoneinfo`/`datetime.astimezone()`. Attribute
each sample's bytes to the period containing its timestamp; a session crossing a boundary is
naturally split because its samples are split.

**Rationale**: UTC storage is unambiguous and survives time-zone and DST changes. SQL handles
the heavy day/month aggregation; only 365 daily rows need Python week grouping, so the history
view stays fast. Storing local dates at write time would become wrong if the user changes time
zone or DST rules.

**Alternatives considered**:
- **Store local timestamps only**: ambiguous across DST and time-zone changes; rejected.
- **Group weeks in SQL with `%W`**: not ISO week numbering; rejected.
- **Precompute aggregates for every period**: extra schema and invalidation logic; deferred
  until benchmarks show a need.

## 11. Alerts and notifications

**Decision**: Keep alert rules in SQLite. Maintain in-memory period totals for session, day,
week, and month while monitoring, seeded from the database at session start. Evaluate rules at
most once per five seconds, which is well within the ten-second alert target. Fire a local
`Gio.Notification` through `Gtk.Application.send_notification()` and record an `alert_events`
row with a unique `(rule_id, period_key)` constraint so a rule cannot fire twice in a period.
If the app starts already above a threshold, show an in-app banner instead of re-sending a
notification.

**Rationale**: No external notification service or extra library is used. In-memory counters
avoid a database query on every tick. The unique constraint makes the "once per period" rule
enforceable even after restarts.

**Alternatives considered**:
- **`libnotify` / `notify-send`**: extra dependency or subprocess; GNotification is built in.
- **Database query every second**: unnecessary I/O; rejected.
- **Repeat notifications until acknowledged**: violates the clarified once-per-period behavior.

## 12. CSV export

**Decision**: Use the standard-library `csv` module. Export session rows for the current
filter or all history. Write UTF-8 with BOM (`utf-8-sig`) for spreadsheet compatibility, with
labeled unit columns. Write to a temporary file in the destination directory, flush/fsync, then
`os.replace()` to the chosen path; delete the temporary file on failure. If the path exists,
ask for confirmation first. Never modify session data during export.

**Rationale**: No third-party export library is needed. The BOM makes Excel and LibreOffice
recognize UTF-8, while the content remains UTF-8. The atomic replacement avoids leaving a
partial CSV when the disk is full or the export is interrupted.

**Alternatives considered**:
- **OpenPyXL/XLSX**: extra dependency and heavier output; CSV is required.
- **Direct write to the destination**: can leave a truncated file; rejected.
- **UTF-8 without BOM**: fine for LibreOffice but less reliable in older Excel versions.

## 13. Historical charts and Matplotlib

**Decision**: Do not use Matplotlib in v1. Present history and FUP correlation with native GTK
lists, labels, and summary cards. If a visual plot is added later, use a `Gtk.DrawingArea` with
the Cairo context already supplied by GTK, behind a small optional widget; do not add a
plotting dependency to the core app.

**Rationale**: The specification requires history, filtering, correlation, and an observed
range, not charts. Matplotlib pulls in NumPy, font caches, and a large memory footprint, which
conflicts directly with the low-RAM/CPU and minimal-dependency principles. The correlation
view is clearer as a table of drop points plus a labeled range than as a decorative plot.

**Alternatives considered**:
- **Matplotlib**: rejected as unnecessary for the required functionality; revisit only if a
  future specification explicitly requires rich charts.
- **Gtk.DrawingArea/Cairo**: kept as the future option because GTK already provides the drawing
  context and no new runtime package is required.
- **Web chart library**: forbidden by the no-web-runtime constraint.

## 14. Testing strategy

**Decision**: Use `pytest` as a development-only dependency. Keep domain logic pure and
injectable. Provide fake implementations for the NetworkManager backend, sysfs counter source,
clock, and notification sender. Use temporary SQLite databases for repository and migration
tests. Run UI smoke tests under `xvfb-run` only when a display is available; critical logic
tests must run headlessly with no network, no root, and no physical phone.

**Rationale**: Pytest's fixtures and parametrization make the boundary and recovery cases
practical. The app has clear adapters, so most tests need no D-Bus or GTK display. Keeping
pytest out of runtime dependencies satisfies the minimal-dependency principle.

**Alternatives considered**:
- **`unittest` only**: zero dev dependency, but slower to write and less expressive for
  parametrized time/boundary cases.
- **Real NetworkManager integration in CI**: non-deterministic and requires a desktop bus;
  rejected for unit tests, retained as a manual smoke test.
- **Real traffic generation**: needs a live hotspot and root for shaping; kept as an optional
  manual validation, not an automated gate.

## 15. Packaging and runtime dependencies

**Decision**: Use `pyproject.toml` with setuptools and a `gui-scripts` entry point. Declare no
third-party runtime Python packages; rely on Ubuntu system packages:
`python3 (>=3.10)`, `python3-gi`, `gir1.2-gtk-4.0`, `libglib2.0-0`, `network-manager`, and
`libsqlite3-0`. `sqlite3`, `csv`, `logging`, `zoneinfo`, and `statistics` come from the Python
standard library. Keep `pytest` in an optional `dev` extra. Provide a `.desktop` file and icon
for notifications and desktop integration; package as a `.deb` in a later implementation task.

**Rationale**: This is the smallest dependency set that satisfies GTK 4, NetworkManager D-Bus,
SQLite, and notifications on Ubuntu. No pip build is required to install PyGObject if the
system package is used. A `.deb` gives a native install/uninstall path and supports the
constitution's packaging requirement.

**Alternatives considered**:
- **Flatpak/Snap**: extra runtime and sandbox permissions for NetworkManager/sysfs; deferred.
- **Bundling PyGObject/GTK via pip**: fragile and duplicates system libraries; rejected.
- **Electron/Node**: excluded.
- **Matplotlib/libadwaita**: excluded to keep the dependency and memory footprint minimal.

## 16. Concurrency, resource profile, and error handling

**Decision**: One GTK main loop, one SQLite connection on the main thread, one 1 Hz timer while
monitoring, and no background threads in the core path. Database work is limited to one
checkpoint every 30 seconds and one sample per minute. Statistics and CSV export are synchronous
unless benchmarks exceed 200 ms, in which case they move to a short-lived worker with its own
read-only connection. Logging goes to stderr/journal only, never to a remote service, and never
includes packet content.

**Rationale**: The workload is tiny and periodic; threads would add complexity without a
measurable benefit. Keeping all database access on one thread avoids locking and lifecycle
bugs. The resource budget (200 MB RSS / 2% monitoring CPU / 1% idle) is achievable with native
GTK widgets, no NumPy, no web engine, and no per-second database writes.

**Alternatives considered**:
- **Worker thread for sampling**: creates cross-thread UI update problems; rejected.
- **asyncio integration**: duplicates the GLib loop; rejected.
- **Per-second SQLite writes**: excessive I/O and battery cost; rejected.
- **File logging with rotation**: extra state and potential privacy leak; stderr/journal is
  enough for a desktop app.

## 17. Resolved unknowns

| Unknown | Resolution |
|---------|------------|
| Supported Python/GTK versions | Python 3.10+; GTK 4.6+ / PyGObject 3.42+ on Ubuntu 22.04 and 24.04 LTS |
| Network discovery API | NetworkManager D-Bus via `Gio.DBusProxy`; no `nmcli` subprocess |
| Traffic counter source | `/sys/class/net/<iface>/statistics/{rx,tx}_bytes` |
| Connection identity | Normalized NM UUID + SSID + BSSID, with explicit confirmation fallback; interface name is metadata only |
| Sampling model | 1 Hz GLib timer; 3 s display window; 60 s evaluation window |
| Baseline method | 10-minute median warm-up; upward-only adaptation; 50%/2-minute drop rule |
| Recovery model | 30-second checkpoint; resume or finalize; recovery gap excluded |
| Statistics time model | UTC storage; local day/month SQL buckets; ISO week grouping in Python |
| Charts | No Matplotlib; native GTK lists and labels; optional Cairo later |
| Testing | pytest (dev only), fake adapters, temporary SQLite, headless core tests |
| Packaging | pyproject + system packages; `.deb` in a later task |
