# Quickstart Validation Guide: Mobile Data Monitor

**Feature**: `specs/001-mobile-data-usage-monitor`
**Date**: 2026-12-14
**Purpose**: Prove the planned application works end-to-end on Ubuntu without root and without
internet access beyond the monitored connection.

> This guide describes commands and scenarios for the implementation phase. No application
> code exists yet; file paths and command names below are the planned interfaces.

## 1. Prerequisites

### System

- Ubuntu 22.04 LTS or 24.04 LTS desktop, x86-64
- Python 3.10 or newer
- GTK 4.6 or newer with PyGObject 3.42 or newer
- NetworkManager running and managing the Wi-Fi device
- SQLite 3.37 or newer (provided by the system and Python standard library)
- A phone that can create a Wi-Fi hotspot

Install system packages once (requires administrator rights for installation only):

```bash
sudo apt update
sudo apt install python3 python3-gi gir1.2-gtk-4.0 libglib2.0-0 \
  network-manager libsqlite3-0
```

The application itself MUST run as the normal desktop user. Do not run it with `sudo`.

### Development environment

After the implementation phase adds `pyproject.toml`:

```bash
cd /home/mike/Documents/IA-PROJECTS-NOV-2026/project-mobile-data-monitor
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
python3 -m pip install -e '.[dev]'
```

`--system-site-packages` is required so the virtual environment can see the system PyGObject,
GTK 4, GLib, and Gio bindings. The project declares no third-party runtime Python packages.

Run from source without installing:

```bash
PYTHONPATH=src python3 -m mobile_data_monitor
```

Run the installed entry point:

```bash
mobile-data-monitor
```

## 2. Automated tests

```bash
# All headless tests (no display, no network, no root)
pytest -q

# Domain and adapter tests only
pytest -q tests/unit tests/integration

# Optional GTK smoke tests under a virtual display
xvfb-run -a pytest -q tests/ui
```

Expected:

- All tests pass offline.
- No test requires NetworkManager, a real hotspot, root, or a physical phone.
- Fakes cover NetworkManager signals, sysfs counters, clocks, notifications, and CSV failures.
- The test suite includes resource and 12-month statistics benchmarks.

## 3. End-to-end validation scenarios

### Scenario A — Launch offline

1. Disable Wi-Fi, Ethernet, and any other network connection.
2. Start the app.
3. Confirm the main window opens, the dark native GTK interface is usable, and the app shows a
   clear disconnected state without crashing.
4. Confirm no update check, telemetry, or network error dialog appears.

**Expected**: The app is fully navigable offline; only measurement is unavailable.

### Scenario B — Designate the phone hotspot

1. Enable the phone hotspot and connect the laptop to it.
2. Open the connection selector.
3. Confirm Wi-Fi networks are listed with names and types.
4. Confirm the app does not start monitoring automatically.
5. Select the phone hotspot and confirm the designation.
6. Restart the app and confirm the designation is remembered.

**Expected**: The hotspot is explicitly designated; home fiber and other Wi-Fi networks are not
auto-selected. A suggestion, if shown, is marked unconfirmed.

### Scenario C — Live measurement

1. With the hotspot designated, press Start.
2. Download a known file and upload a known file.
3. Observe downloaded GB, uploaded GB, total GB, download/upload Mbps, and session duration.
4. Minimize the window for one minute, restore it, and confirm counting continued.
5. Stop the session.

**Expected**: Values refresh at least once per second, totals track the reference transfer
within ±2% over a 10-minute test, duration advances, and final values freeze on Stop.

### Scenario D — Exclude home fiber

1. Connect both Ethernet (or home Wi-Fi) and the phone hotspot.
2. Designate the hotspot.
3. Generate traffic over both connections.
4. Confirm only hotspot traffic is counted.
5. Disconnect the hotspot mid-session and confirm counting pauses and warns.
6. Reconnect the same hotspot and confirm counting resumes with unchanged totals.
7. Connect a different network and confirm the app stays paused until the user confirms.

**Expected**: No cross-connection mixing; no silent fallback; same-identity reconnect resumes;
different connections require confirmation.

### Scenario E — History, filters, and CSV

1. Complete several sessions across different days, including one that crosses midnight.
2. Open History and confirm sessions are listed newest first.
3. Open a session and verify its details.
4. Filter by day, week, and month; move to previous and next periods.
5. Export the filtered view and the full history.
6. Open both files in LibreOffice Calc and a second spreadsheet application.

**Expected**: Aggregates match the recorded samples, the midnight session's usage is attributed
correctly across the boundary, filtered CSV rows sum to the selected period totals while
full-history rows show whole-session values, units are labeled, and no partial file is left behind.

### Scenario F — Recovery after an unexpected exit

1. Start a session and generate traffic for at least one minute.
2. Terminate the app abruptly, for example:

   ```bash
   pkill -9 -f mobile_data_monitor
   ```

3. Relaunch the app.
4. Choose Resume.
5. Stop the session and verify totals and duration.
6. Repeat the test and choose Finalize instead.

**Expected**: The interrupted session is detected; Resume keeps one session and excludes the
recovery gap from duration; Finalize ends at the last checkpoint and marks the session recovered;
no usage is double-counted and at most 30 seconds is lost.

### Scenario G — Usage alerts

1. Create a daily alert rule with a low threshold, for example 0.01 GB.
2. Generate enough traffic to cross it.
3. Confirm a local desktop notification appears within 10 seconds.
4. Continue generating traffic and confirm the rule does not notify again that day.
5. Disable the rule and confirm no further notification.
6. Restart the app and confirm the rule persists.

**Expected**: One notification per rule per period; local-only; no repeat flood.

### Scenario H — Baseline and suspected speed drop

Automated tests use a fake traffic source with scripted speed changes. For a manual end-to-end
test, use a disposable test network or virtual machine where the tester can apply traffic
shaping with `tc`; the application itself still runs unprivileged.

1. Generate stable active traffic for at least 10 minutes.
2. Confirm a baseline is displayed with its observation count.
3. Reduce the test link to less than 50% of baseline for at least 2 minutes.
4. Confirm one suspected drop event and one notification, including observed speed, baseline,
   link quality when available, and cumulative cycle usage.
5. Restore speed and confirm the event ends.
6. Repeat with a 30-second dip and confirm no event.
7. Leave the link idle and confirm no event.

**Expected**: Sustained drops are detected; brief dips and idle periods are ignored; events are
labeled suspected, not confirmed FUP.

### Scenario I — FUP correlation

1. Configure the usage cycle start day as 1–31 and confirm a day beyond a short month's length
   clamps to that month's last day.
2. Seed at least three suspected drop events at known cumulative usage levels (using the test
   fixture or real observations).
3. Open the correlation view.
4. Confirm each event shows timestamp, observed speed, link quality when available, and
   cumulative usage.
5. Confirm the view shows an observed range and median, labeled as an estimate.
6. Delete one event and confirm the estimate falls back to "insufficient data" below three.
7. Reset the cycle counter and confirm history is not deleted.

**Expected**: No prior FUP limit is required; estimates are transparent and never presented as
confirmed.

### Scenario J — Resource and privacy checks

While monitoring:

```bash
ps -o pid,rss,pcpu,etime,cmd -C python3 | grep mobile_data_monitor
```

- Resident memory MUST stay at or below 200 MB.
- Average CPU MUST stay at or below 2% on the reference machine.
- With no active session, average CPU MUST stay at or below 1%.

Check outbound connections:

```bash
ss -tupn | grep -i mobile_data_monitor || true
```

**Expected**: No outbound TCP/UDP connections to remote services. Local D-Bus and Unix sockets
are allowed. The database is under `~/.local/share/mobile-data-monitor/` with restrictive
permissions.

## 4. Data and privacy checks

```bash
ls -ld ~/.local/share/mobile-data-monitor
ls -l ~/.local/share/mobile-data-monitor/mobile-data-monitor.sqlite3
```

Expected: directory mode `0700`, database file mode `0600`. The app writes no data outside this
directory except the installed desktop entry and icon.

## 5. Troubleshooting

| Symptom | Likely cause | Action |
|---------|--------------|--------|
| `ModuleNotFoundError: gi` | PyGObject not visible | Install `python3-gi`, use system Python or `venv --system-site-packages` |
| `Namespace Gtk not available` | GTK 4 typelib missing | Install `gir1.2-gtk-4.0` |
| "NetworkManager unavailable" | NM not running or D-Bus blocked | Check `systemctl status NetworkManager`; do not run the app as root |
| No hotspot listed | Wi-Fi not managed by NM | Confirm the connection is active in the desktop network menu |
| No notifications | Desktop entry not installed | Install the package or run the notification test with the desktop file present |
| Counting pauses immediately | Interface file missing or permission denied | Check `ls /sys/class/net/<iface>/statistics/`; reconnect the hotspot |
| CSV export fails | Destination not writable or file open | Choose a writable directory and close the file in the spreadsheet |
| Recovery prompt missing | Session ended cleanly or database inaccessible | Check the session state and database permissions |

## 6. Definition of done for validation

- [ ] Scenario A–J executed on Ubuntu 22.04 or 24.04.
- [ ] Automated tests pass offline with no root.
- [ ] No outbound network connections except the monitored interface.
- [ ] Resource budgets verified.
- [ ] Recovery, alerts, speed-drop, and correlation evidence captured.
- [ ] CSV files open correctly in two spreadsheet applications.
